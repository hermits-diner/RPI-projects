#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
9번 · 관제판 GUI   (4종 전부 사용 · 창이 있는 앱)
=====================================================================
한 화면에서 모든 장치를 다룹니다.

  ┌─────────────────────┬──────────────────┐
  │                     │  온도  24.3 ℃    │
  │   웹캠 실시간 화면  │  습도  45 %      │
  │                     │  소리  ▓▓▓░░░    │
  │                     │ [📷 사진] [🔊 말하기] [♥ 하트] │
  └─────────────────────┴──────────────────┘

Sense HAT LED는 마이크 소리 크기를 실시간 VU미터로 보여줍니다.

※ 이 프로그램은 **Pi에 모니터가 연결되어 있어야** 합니다.
   SSH(플랜B)로는 창이 뜨지 않습니다.

실행:  python3 09_dashboard_gui.py
종료:  창 닫기  또는  Ctrl+C
"""
import hashlib
import math
import os
import re
import struct
import subprocess
import sys
import threading
import time
import wave

try:
    import numpy as np
    import cv2
except ImportError:
    sys.exit("OpenCV/numpy가 없습니다.  sudo apt install python3-opencv python3-numpy")
try:
    from sense_hat import SenseHat
except ImportError:
    sys.exit("Sense HAT 라이브러리가 없습니다.  sudo apt install sense-hat  후 재부팅하세요.")
try:
    import tkinter as tk
except ImportError:
    sys.exit("tkinter가 없습니다.  sudo apt install python3-tk")
try:
    from PIL import Image, ImageTk
except ImportError:
    sys.exit("PIL(ImageTk)가 없습니다.  sudo apt install python3-pil python3-pil.imagetk")

# 화면 없는 곳(SSH)에서 실행하면 어차피 안 되므로 먼저 알려주고 멈춥니다
if sys.platform.startswith("linux") and not os.environ.get("DISPLAY") \
        and not os.environ.get("WAYLAND_DISPLAY"):
    sys.exit("화면이 없습니다. 이 프로그램은 Pi에 연결된 모니터에서 실행하세요.\n"
             "(SSH로 접속했다면 창이 뜰 수 없습니다 — 1~8번 프로그램을 쓰세요)")

_LIMIT = float(os.environ.get("DEMO_SECONDS", "0"))

CPU_FACTOR = 1.5     # 온도 보정 세기 (3번 프로젝트와 동일)


# ── 오디오 장치 찾기 ─────────────────────────────────────────────────
def find_audio(cmd, keywords):
    try:
        out = subprocess.run([cmd, "-l"], capture_output=True, text=True).stdout
    except FileNotFoundError:
        return None
    cards = re.findall(r"^card (\d+): \S+ \[([^\]]*)\], device (\d+):", out, re.M)
    if not cards:
        return None
    for num, name, dev in cards:
        if any(k.lower() in name.lower() for k in keywords):
            return "plughw:%s,%s" % (num, dev)
    return "plughw:%s,%s" % (cards[0][0], cards[0][2])


SPEAKER = find_audio("aplay", ["USB", "Audio Device", "Speaker"])
MIC = find_audio("arecord", ["C270", "Webcam", "USB"])


def make_beep(path, freq=1400, seconds=0.07, volume=0.4):
    rate, frames = 44100, bytearray()
    total = int(rate * seconds)
    for i in range(total):
        fade = min(1.0, min(i, total - i) / (rate * 0.008))
        frames += struct.pack("<h", int(32767 * volume * fade *
                                        math.sin(2 * math.pi * freq * i / rate)))
    with wave.open(path, "w") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(bytes(frames))


SHUTTER = "/tmp/dash_shutter.wav"


def shutter_sound():
    if not SPEAKER:
        return
    if not os.path.exists(SHUTTER):
        make_beep(SHUTTER)
    subprocess.Popen(["aplay", "-q", "-D", SPEAKER, SHUTTER])


def say_async(text, done=lambda: None):
    """한국어 음성을 다른 스레드에서 재생합니다 (창이 멈추지 않게)."""
    def work():
        if SPEAKER:
            path = "/tmp/tts_%s.mp3" % hashlib.md5(text.encode()).hexdigest()[:12]
            try:
                if not os.path.exists(path):
                    from gtts import gTTS
                    gTTS(text=text, lang="ko").save(path)
                subprocess.run(["mpg123", "-q", "-a", SPEAKER, path])
            except FileNotFoundError:
                print("(mpg123이 없습니다.  sudo apt install mpg123)")
            except Exception as error:
                print("(음성 실패: %s — 인터넷 확인)" % error)
        else:
            print("[음성]", text)
        done()
    threading.Thread(target=work, daemon=True).start()


# ── 마이크: 창이 멈추지 않게 안 기다리고 읽기 ────────────────────────
class MicMeter:
    def __init__(self, device):
        self.proc = None
        self.value = 0.0
        if not device:
            return
        try:
            self.proc = subprocess.Popen(
                ["arecord", "-q", "-D", device, "-f", "S16_LE", "-r", "16000",
                 "-c", "1", "-t", "raw"], stdout=subprocess.PIPE)
            os.set_blocking(self.proc.stdout.fileno(), False)
        except (FileNotFoundError, OSError):
            self.proc = None

    def poll(self):
        """쌓인 소리를 있는 만큼만 읽어 크기를 갱신합니다. (기다리지 않음)"""
        if not self.proc:
            return self.value
        try:
            raw = self.proc.stdout.read(16384)
        except (BlockingIOError, ValueError, OSError):
            raw = None
        if raw:
            if len(raw) % 2:
                raw = raw[:-1]
            data = np.frombuffer(raw[-4096:], dtype=np.int16).astype(np.float32)
            if data.size:
                self.value = float(np.sqrt((data ** 2).mean())) / 32768
        else:
            self.value *= 0.8          # 새 소리가 없으면 서서히 내려감
        return self.value

    def close(self):
        if self.proc:
            self.proc.terminate()


# ── 온도 보정 (3번 프로젝트와 동일) ──────────────────────────────────
def cpu_temperature():
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            return int(f.read()) / 1000
    except (OSError, ValueError):
        return 0.0


def real_temperature(sense):
    sensor = (sense.get_temperature_from_humidity() +
              sense.get_temperature_from_pressure()) / 2
    cpu = cpu_temperature()
    if cpu <= 0:
        return sensor
    return sensor - (cpu - sensor) / CPU_FACTOR


HEART = [
    "01100110",
    "11111111",
    "11111111",
    "11111111",
    "01111110",
    "00111100",
    "00011000",
    "00000000",
]


# ── 창 ────────────────────────────────────────────────────────────────
class App:
    def __init__(self):
        self.sense = SenseHat()
        self.sense.low_light = True

        self.cap = cv2.VideoCapture(0, cv2.CAP_V4L2)
        if not self.cap.isOpened():
            sys.exit("웹캠을 열지 못했습니다. USB를 다시 꽂고  ls /dev/video*  로 확인하세요.")
        self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        for _ in range(5):
            self.cap.read()

        self.mic = MicMeter(MIC)
        os.makedirs("photos", exist_ok=True)
        self.last_frame = None
        self.heart_until = 0.0
        self.alive = True

        # --- 화면 구성 ---------------------------------------------------
        self.root = tk.Tk()
        self.root.title("라즈베리파이 관제판")
        self.root.configure(bg="#101418")
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.video = tk.Label(self.root, bg="#000000")
        self.video.grid(row=0, column=0, rowspan=6, padx=10, pady=10)

        def label(row, text, size, color="#e8edf2"):
            item = tk.Label(self.root, text=text, fg=color, bg="#101418",
                            font=("Helvetica", size, "bold"))
            item.grid(row=row, column=1, sticky="w", padx=14, pady=2)
            return item

        self.temp_label = label(0, "온도  --.- ℃", 26, "#ffb26b")
        self.hum_label = label(1, "습도  -- %", 20)
        self.press_label = label(2, "기압  ---- hPa", 14, "#9fb0c0")

        tk.Label(self.root, text="소리 크기", fg="#9fb0c0", bg="#101418",
                 font=("Helvetica", 11)).grid(row=3, column=1, sticky="w", padx=14)
        self.mic_bar = tk.Canvas(self.root, width=220, height=22,
                                 bg="#1c232b", highlightthickness=0)
        self.mic_bar.grid(row=4, column=1, sticky="w", padx=14)

        buttons = tk.Frame(self.root, bg="#101418")
        buttons.grid(row=5, column=1, sticky="w", padx=10, pady=10)
        self.photo_button = tk.Button(buttons, text="📷 사진 찍기", command=self.take_photo,
                                      font=("Helvetica", 13), width=11)
        self.photo_button.pack(side="left", padx=4)
        self.speak_button = tk.Button(buttons, text="🔊 날씨 말하기", command=self.speak,
                                      font=("Helvetica", 13), width=12)
        self.speak_button.pack(side="left", padx=4)
        tk.Button(buttons, text="♥ 하트", command=self.heart,
                  font=("Helvetica", 13), width=7).pack(side="left", padx=4)

        self.status = tk.Label(self.root, text="시작했습니다", fg="#6cb6ff", bg="#101418",
                               font=("Helvetica", 12))
        self.status.grid(row=6, column=0, columnspan=2, sticky="w", padx=12, pady=(0, 10))

        if not MIC:
            self.status.config(text="[주의] 마이크를 찾지 못했습니다 (소리 막대는 0에 머뭅니다)")

        # --- 주기 작업 ---------------------------------------------------
        self.update_video()
        self.update_sensors()
        self.update_mic()
        if _LIMIT:
            self.root.after(int(_LIMIT * 1000), self.on_close)

    # 웹캠 화면 (0.06초마다)
    def update_video(self):
        if not self.alive:
            return
        ok, frame = self.cap.read()
        if ok:
            self.last_frame = frame
            view = cv2.flip(cv2.resize(frame, (480, 360)), 1)     # 거울처럼
            rgb = cv2.cvtColor(view, cv2.COLOR_BGR2RGB)
            image = ImageTk.PhotoImage(Image.fromarray(rgb))
            self.video.configure(image=image)
            self.video.image = image                              # 참조 유지 (필수)
        self.root.after(60, self.update_video)

    # 센서 (1초마다)
    def update_sensors(self):
        if not self.alive:
            return
        try:
            self.temp_label.config(text="온도  %.1f ℃" % real_temperature(self.sense))
            self.hum_label.config(text="습도  %.0f %%" % self.sense.get_humidity())
            self.press_label.config(text="기압  %.0f hPa" % self.sense.get_pressure())
        except Exception as error:
            self.status.config(text="센서 읽기 실패: %s" % error)
        self.root.after(1000, self.update_sensors)

    # 마이크 막대 + LED VU미터 (0.08초마다)
    def update_mic(self):
        if not self.alive:
            return
        level = self.mic.poll()
        self.mic_bar.delete("all")
        width = int(min(1.0, level * 8) * 220)
        color = "#e3554a" if level > 0.09 else "#3fb950"
        self.mic_bar.create_rectangle(0, 0, width, 22, fill=color, width=0)

        if time.time() >= self.heart_until:        # 하트 표시 중이 아니면 VU미터
            filled = int(min(1.0, level * 8) * 8)
            pixels = []
            for y in range(8):
                row = 8 - y
                if row <= filled:
                    rgb = (200, 40, 0) if row >= 7 else (0, 150, 50)
                else:
                    rgb = (0, 0, 0)
                pixels.extend([rgb] * 8)
            self.sense.set_pixels(pixels)
        self.root.after(80, self.update_mic)

    # 버튼들
    def take_photo(self):
        if self.last_frame is None:
            self.status.config(text="아직 화면이 없습니다")
            return
        shutter_sound()
        name = "photos/dashboard_%s.jpg" % time.strftime("%Y%m%d_%H%M%S")
        cv2.imwrite(name, self.last_frame)
        self.status.config(text="저장했습니다: " + name)

    def speak(self):
        self.speak_button.config(state="disabled")
        text = "지금 온도는 %d도, 습도는 %d 퍼센트입니다" % (
            round(real_temperature(self.sense)), round(self.sense.get_humidity()))
        self.status.config(text="말하는 중...")
        say_async(text, done=lambda: self.root.after(0, self._speak_done))

    def _speak_done(self):
        if self.alive:
            self.speak_button.config(state="normal")
            self.status.config(text="말했습니다")

    def heart(self):
        pixels = []
        for row in HEART:
            for ch in row:
                pixels.append((230, 30, 60) if ch == "1" else (0, 0, 0))
        self.sense.set_pixels(pixels)
        self.heart_until = time.time() + 2.0

    def on_close(self):
        if not self.alive:
            return
        self.alive = False
        self.mic.close()
        self.cap.release()
        try:
            self.sense.clear()
        except Exception:
            pass
        self.root.destroy()
        print("종료했습니다. photos/ 폴더를 확인하세요.")

    def run(self):
        self.root.mainloop()


def main():
    App().run()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n중단했습니다.")
