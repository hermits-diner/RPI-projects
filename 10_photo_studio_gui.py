#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
10번 · 필터 사진관 GUI   (창이 있는 앱)
=====================================================================
실시간 미리보기에 필터를 골라 씌우고, 타이머로 사진을 찍는 사진관입니다.

  · 필터: 원본 / 만화 / 스케치 / 흑백 / 빨강만 남기기  (실시간 적용)
  · [3초 타이머 촬영] 버튼 → LED 3-2-1 + 비프음 → 찰칵
  · 원본과 필터 적용본이 photos/ 폴더에 저장되고, 방금 찍은 사진이 옆에 표시

※ 이 프로그램은 **Pi에 모니터가 연결되어 있어야** 합니다.
   SSH(플랜B)로는 창이 뜨지 않습니다.

실행:  python3 10_photo_studio_gui.py
종료:  창 닫기  또는  Ctrl+C
"""
import math
import os
import re
import struct
import subprocess
import sys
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

if sys.platform.startswith("linux") and not os.environ.get("DISPLAY") \
        and not os.environ.get("WAYLAND_DISPLAY"):
    sys.exit("화면이 없습니다. 이 프로그램은 Pi에 연결된 모니터에서 실행하세요.\n"
             "(SSH로 접속했다면 창이 뜰 수 없습니다 — 1~8번 프로그램을 쓰세요)")

_LIMIT = float(os.environ.get("DEMO_SECONDS", "0"))


# ── 오디오 ────────────────────────────────────────────────────────────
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


def make_beep(path, freq, seconds=0.12, volume=0.4):
    rate, frames = 44100, bytearray()
    total = int(rate * seconds)
    for i in range(total):
        fade = min(1.0, min(i, total - i) / (rate * 0.01))
        frames += struct.pack("<h", int(32767 * volume * fade *
                                        math.sin(2 * math.pi * freq * i / rate)))
    with wave.open(path, "w") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(bytes(frames))


def beep(freq):
    if not SPEAKER:
        return
    path = "/tmp/studio_%d.wav" % freq
    if not os.path.exists(path):
        make_beep(path, freq)
    subprocess.Popen(["aplay", "-q", "-D", SPEAKER, path])


# ── 필터 ─────────────────────────────────────────────────────────────
def filter_cartoon(frame):
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    gray = cv2.medianBlur(gray, 5)
    edges = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C,
                                  cv2.THRESH_BINARY, 9, 9)
    color = cv2.bilateralFilter(frame, 9, 250, 250)
    return cv2.bitwise_and(color, color, mask=edges)


def filter_sketch(frame):
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(255 - gray, (21, 21), 0)
    sketch = cv2.divide(gray, 255 - blurred, scale=256)
    return cv2.cvtColor(sketch, cv2.COLOR_GRAY2BGR)


def filter_gray(frame):
    return cv2.cvtColor(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)


def filter_redpop(frame):
    """빨간 것만 색을 남기고 나머지는 흑백으로."""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array((0, 120, 80), np.uint8),
                       np.array((10, 255, 255), np.uint8))
    mask |= cv2.inRange(hsv, np.array((170, 120, 80), np.uint8),
                        np.array((179, 255, 255), np.uint8))
    gray = filter_gray(frame)
    mask3 = cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR) > 0
    return np.where(mask3, frame, gray)


FILTERS = [
    ("원본", "original", None),
    ("만화", "cartoon", filter_cartoon),
    ("스케치", "sketch", filter_sketch),
    ("흑백", "gray", filter_gray),
    ("빨강만", "redpop", filter_redpop),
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

        os.makedirs("photos", exist_ok=True)
        self.alive = True
        self.shooting = False

        self.root = tk.Tk()
        self.root.title("필터 사진관")
        self.root.configure(bg="#101418")
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.video = tk.Label(self.root, bg="#000000")
        self.video.grid(row=0, column=0, rowspan=4, padx=10, pady=10)

        tk.Label(self.root, text="필터 고르기", fg="#e8edf2", bg="#101418",
                 font=("Helvetica", 14, "bold")).grid(row=0, column=1, sticky="w", padx=14)
        self.choice = tk.StringVar(value="원본")
        radios = tk.Frame(self.root, bg="#101418")
        radios.grid(row=1, column=1, sticky="nw", padx=14)
        for name, _slug, _func in FILTERS:
            tk.Radiobutton(radios, text=name, value=name, variable=self.choice,
                           fg="#e8edf2", bg="#101418", selectcolor="#26303a",
                           activebackground="#101418", activeforeground="#e8edf2",
                           font=("Helvetica", 13), anchor="w"
                           ).pack(fill="x", pady=2)

        self.shoot_button = tk.Button(self.root, text="⏱  3초 타이머 촬영",
                                      command=self.start_countdown,
                                      font=("Helvetica", 14, "bold"), width=16)
        self.shoot_button.grid(row=2, column=1, padx=14, pady=8, sticky="w")

        self.thumb = tk.Label(self.root, bg="#1c232b", width=200, height=150)
        self.thumb.grid(row=3, column=1, padx=14, pady=4, sticky="nw")

        self.status = tk.Label(self.root, text="필터를 고르고 촬영 버튼을 누르세요",
                               fg="#6cb6ff", bg="#101418", font=("Helvetica", 12))
        self.status.grid(row=4, column=0, columnspan=2, sticky="w", padx=12, pady=(0, 10))

        self.update_video()
        if _LIMIT:
            self.root.after(int(_LIMIT * 1000), self.on_close)

    def current_filter(self):
        for name, slug, func in FILTERS:
            if name == self.choice.get():
                return name, slug, func
        return FILTERS[0]

    # 미리보기 (0.1초마다 — 만화 필터가 무거워서 여유 있게)
    def update_video(self):
        if not self.alive:
            return
        ok, frame = self.cap.read()
        if ok:
            small = cv2.resize(frame, (400, 300))
            _name, _slug, func = self.current_filter()
            if func is not None:
                try:
                    small = func(small)
                except Exception as error:
                    self.status.config(text="필터 오류: %s" % error)
            view = cv2.flip(small, 1)                       # 거울처럼
            rgb = cv2.cvtColor(view, cv2.COLOR_BGR2RGB)
            image = ImageTk.PhotoImage(Image.fromarray(rgb))
            self.video.configure(image=image)
            self.video.image = image                        # 참조 유지 (필수)
        self.root.after(100, self.update_video)

    # 3-2-1 카운트다운 → 촬영
    def start_countdown(self):
        if self.shooting:
            return
        self.shooting = True
        self.shoot_button.config(state="disabled")
        self.countdown(3)

    def countdown(self, n):
        if not self.alive:
            return
        if n == 0:
            self.capture()
            return
        self.status.config(text="%d..." % n)
        self.sense.show_letter(str(n), text_colour=[255, 255, 255])
        beep(660 + n * 110)
        self.root.after(700, self.countdown, n - 1)

    def capture(self):
        self.sense.clear((255, 255, 255))                   # 플래시
        for _ in range(3):                                  # 옛 프레임 버리기
            self.cap.read()
        ok, frame = self.cap.read()
        self.sense.clear()
        beep(1500)                                          # 찰칵
        if ok:
            stamp = time.strftime("%Y%m%d_%H%M%S")
            name, slug, func = self.current_filter()
            original = "photos/studio_%s.jpg" % stamp
            cv2.imwrite(original, frame)
            saved = original
            if func is not None:
                filtered = func(frame)
                saved = "photos/studio_%s_%s.jpg" % (stamp, slug)
                cv2.imwrite(saved, filtered)
                shown = filtered
            else:
                shown = frame
            # 방금 찍은 사진을 옆에 작게 표시
            thumb = cv2.cvtColor(cv2.resize(shown, (200, 150)), cv2.COLOR_BGR2RGB)
            image = ImageTk.PhotoImage(Image.fromarray(thumb))
            self.thumb.configure(image=image, width=200, height=150)
            self.thumb.image = image
            self.status.config(text="저장했습니다: " + saved)
        else:
            self.status.config(text="사진을 찍지 못했습니다")
        self.shooting = False
        self.shoot_button.config(state="normal")

    def on_close(self):
        if not self.alive:
            return
        self.alive = False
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
