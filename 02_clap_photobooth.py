#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
2번 · 박수 셀카 부스   (4종 전부 사용)
=====================================================================
박수를 두 번 치면 LED에 3-2-1 카운트다운이 뜨고 사진이 찍힙니다.
원본과 만화 필터 두 장이 photos/ 폴더에 저장됩니다.

실행:  python3 02_clap_photobooth.py
종료:  조이스틱 가운데 누르기  또는  Ctrl+C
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

_LIMIT = float(os.environ.get("DEMO_SECONDS", "0"))

CLAP_GAP = 1.2          # 박수 두 번 사이 최대 간격(초)
COOLDOWN = 0.25         # 박수 하나를 여러 번 세지 않기 위한 간격(초)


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
MIC = find_audio("arecord", ["C270", "Webcam", "USB"])


def beep(freq=880, seconds=0.15, volume=0.4, wait=True):
    """삐- 소리. wav 파일을 파이썬으로 직접 만들어 재생합니다."""
    if not SPEAKER:
        return
    path = "/tmp/beep_%d_%d.wav" % (freq, int(seconds * 1000))
    if not os.path.exists(path):
        rate, frames = 44100, bytearray()
        total = int(rate * seconds)
        for i in range(total):
            fade = min(1.0, min(i, total - i) / (rate * 0.01))    # 딸깍 소리 방지
            frames += struct.pack("<h", int(32767 * volume * fade *
                                            math.sin(2 * math.pi * freq * i / rate)))
        with wave.open(path, "w") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(rate)
            out.writeframes(bytes(frames))
    runner = subprocess.run if wait else subprocess.Popen
    runner(["aplay", "-q", "-D", SPEAKER, path])


class Microphone:
    """arecord를 하나만 띄워두고 계속 읽습니다. (매번 실행하면 박수를 놓칩니다)"""

    def __init__(self, device):
        self.proc = None
        self.dead_warned = False
        if not device:
            return
        self.proc = subprocess.Popen(
            ["arecord", "-q", "-D", device, "-f", "S16_LE", "-r", "16000",
             "-c", "1", "-t", "raw"], stdout=subprocess.PIPE)

    def level(self):
        """지금 소리 크기 0.0 ~ 1.0"""
        if not self.proc:
            time.sleep(0.05)      # 마이크가 없을 때 CPU를 100% 쓰지 않도록
            return 0.0
        if self.proc.poll() is not None:           # arecord가 도중에 죽었음
            if not self.dead_warned:
                print("[주의] 마이크 녹음이 끊겼습니다. arecord -l 로 장치를 확인하세요.")
                self.dead_warned = True
            time.sleep(0.05)
            return 0.0
        raw = self.proc.stdout.read(2048)          # 약 64ms
        if not raw:
            return 0.0
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
        return float(np.sqrt((data ** 2).mean())) / 32768

    def drain(self):
        """쌓여 있는 오래된 소리를 전부 버립니다.

        카운트다운(약 2초) 동안은 아무도 읽지 않아 소리가 밀려 있는데,
        그 안에는 방금 우리가 낸 비프음도 들어 있습니다.
        안 버리면 그 비프음이 박수로 인식돼 혼자 또 찍습니다.
        """
        if not self.proc or self.proc.poll() is not None:
            return
        fd = self.proc.stdout.fileno()
        os.set_blocking(fd, False)
        try:
            while self.proc.stdout.read(65536):
                pass
        except (BlockingIOError, ValueError, OSError):
            pass
        finally:
            os.set_blocking(fd, True)

    def close(self):
        if self.proc:
            self.proc.terminate()


# ── 본체 ──────────────────────────────────────────────────────────────
def cartoon(frame):
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    gray = cv2.medianBlur(gray, 5)
    edges = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C,
                                  cv2.THRESH_BINARY, 9, 9)
    color = cv2.bilateralFilter(frame, 9, 250, 250)
    return cv2.bitwise_and(color, color, mask=edges)


def main():
    sense = SenseHat()
    sense.low_light = True

    cap = cv2.VideoCapture(0, cv2.CAP_V4L2)
    if not cap.isOpened():
        sys.exit("웹캠을 열지 못했습니다. USB를 다시 꽂고  ls /dev/video*  로 확인하세요.")
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    for _ in range(5):
        cap.read()

    mic = Microphone(MIC)
    if not MIC:
        print("[주의] 마이크를 찾지 못했습니다. arecord -l 로 확인하세요.")
    os.makedirs("photos", exist_ok=True)

    # 조용한 상태를 재서 기준값을 자동으로 정합니다 (교실마다 다르므로)
    print("조용히 해주세요. 2초간 주변 소음을 잽니다...")
    sense.clear((0, 0, 60))
    samples = []
    quiet_until = time.time() + 2
    while time.time() < quiet_until:
        samples.append(mic.level())
    quiet = sum(samples) / max(1, len(samples))
    threshold = max(quiet * 4, 0.02)
    sense.clear()
    print("조용할 때 %.4f  →  박수 기준값 %.4f" % (quiet, threshold))
    print("박수를 두 번 치면 사진을 찍습니다. 조이스틱 가운데를 누르면 끝납니다.")

    claps = []
    start = time.time()
    try:
        while True:
            now = time.time()
            if mic.level() > threshold:
                if not claps or now - claps[-1] > COOLDOWN:
                    claps.append(now)
                    print("  박수! (%d번째)" % len(claps))

            claps = [t for t in claps if now - t <= CLAP_GAP]

            if len(claps) >= 2:
                claps = []
                for n in (3, 2, 1):
                    sense.show_letter(str(n), text_colour=[255, 255, 255])
                    beep(660 + n * 110, 0.12, wait=False)
                    time.sleep(0.7)
                sense.clear((255, 255, 255))          # 플래시
                for _ in range(3):                     # 카운트다운 동안 쌓인 옛 프레임 버리기
                    cap.read()                         # (안 버리면 3초 전 장면이 찍힙니다)
                ok, frame = cap.read()
                sense.clear()
                beep(1500, 0.06)                       # 찰칵
                if ok:
                    stamp = time.strftime("%Y%m%d_%H%M%S")
                    cv2.imwrite("photos/photo_%s.jpg" % stamp, frame)
                    cv2.imwrite("photos/photo_%s_cartoon.jpg" % stamp, cartoon(frame))
                    print("  저장: photos/photo_%s.jpg (+만화 필터)" % stamp)
                else:
                    print("  사진을 찍지 못했습니다.")
                time.sleep(1.0)
                mic.drain()        # 밀린 소리(우리가 낸 비프음 포함)를 버리고 새로 듣기

            for event in sense.stick.get_events():
                if event.action == "pressed" and event.direction == "middle":
                    return
            if _LIMIT and time.time() - start > _LIMIT:
                return
    finally:
        mic.close()
        sense.clear()
        cap.release()
        print("종료했습니다. photos/ 폴더를 확인하세요.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n중단했습니다.")
