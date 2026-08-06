#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
8번 · 색깔 추적 레이더
=====================================================================
빨간 물체를 카메라 앞에서 움직이면 LED 위에 점이 따라다닙니다.
물체가 가까워질수록(화면에서 커질수록) 삐- 소리가 빨라집니다. 주차 센서처럼.

  조이스틱 좌/우 : 추적할 색 바꾸기 (빨강 → 파랑 → 초록 → 노랑)
  조이스틱 아래  : 종료

※ 물체를 못 찾으면 mask_debug.jpg 를 열어보세요. 흰 부분이 지금 찾고 있는 영역입니다.

실행:  python3 08_color_radar.py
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

MIN_AREA = 400        # 이보다 작은 덩어리는 무시 (노이즈)

# HSV 색 범위. H는 0~179 입니다. 형광등에 반응하면 뒤의 두 숫자(채도/명도)를 올리세요.
COLORS = [
    ("빨강", [((0, 120, 80), (10, 255, 255)), ((170, 120, 80), (179, 255, 255))], (255, 0, 0)),
    ("파랑", [((86, 110, 70), (130, 255, 255))], (0, 60, 255)),
    ("초록", [((36, 90, 70), (85, 255, 255))], (0, 220, 60)),
    ("노랑", [((23, 110, 90), (34, 255, 255))], (255, 210, 0)),
]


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
BEEP = "/tmp/radar_beep.wav"


def make_beep():
    rate, seconds, volume, freq = 44100, 0.06, 0.35, 1200
    frames = bytearray()
    total = int(rate * seconds)
    for i in range(total):
        fade = min(1.0, min(i, total - i) / (rate * 0.008))
        frames += struct.pack("<h", int(32767 * volume * fade *
                                        math.sin(2 * math.pi * freq * i / rate)))
    with wave.open(BEEP, "w") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(bytes(frames))


def beep():
    if not SPEAKER:
        return
    if not os.path.exists(BEEP):
        make_beep()
    subprocess.Popen(["aplay", "-q", "-D", SPEAKER, BEEP])


def find_object(frame, ranges):
    """색 물체를 찾습니다. (찾음?, 가로 0~1, 세로 0~1, 크기 0~1, 마스크)"""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    mask = None
    for low, high in ranges:
        part = cv2.inRange(hsv, np.array(low, dtype=np.uint8),
                           np.array(high, dtype=np.uint8))
        mask = part if mask is None else cv2.bitwise_or(mask, part)
    mask = cv2.erode(mask, None, iterations=2)
    mask = cv2.dilate(mask, None, iterations=2)

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return False, 0.5, 0.5, 0.0, mask
    biggest = max(contours, key=cv2.contourArea)
    area = cv2.contourArea(biggest)
    if area < MIN_AREA:
        return False, 0.5, 0.5, 0.0, mask
    x, y, w, h = cv2.boundingRect(biggest)
    height, width = frame.shape[:2]
    return (True, (x + w / 2) / width, (y + h / 2) / height,
            area / (width * height), mask)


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

    index = 0
    print("레이더 시작. 지금 추적하는 색: %s  (조이스틱 좌우 = 색 바꾸기, 아래 = 종료)"
          % COLORS[index][0])

    next_beep = 0.0
    last_debug = 0.0
    start = time.time()
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.2)
                continue

            name, ranges, colour = COLORS[index]
            found, cx, cy, size, mask = find_object(frame, ranges)

            pixels = [(0, 0, 0)] * 64
            pixels[index] = colour                     # 맨 윗줄에 지금 색 표시
            if found:
                gx = 7 - int(min(7, max(0, cx * 8)))   # 거울처럼 좌우 뒤집기
                gy = int(min(7, max(0, cy * 8)))
                if gy == 0 and gx == index:            # 색 표시와 겹치면 한 칸 아래로
                    gy = 1
                pixels[gy * 8 + gx] = colour

                # 가까울수록(크게 보일수록) 삐- 간격이 짧아집니다
                ratio = min(1.0, size / 0.25)
                interval = 1.0 - 0.9 * ratio
                now = time.time()
                if now >= next_beep:
                    beep()
                    next_beep = now + max(0.09, interval)
            else:
                next_beep = 0.0
            sense.set_pixels(pixels)

            # 색을 못 찾을 때 원인을 눈으로 볼 수 있게 3초마다 마스크를 저장
            if not found and time.time() - last_debug > 3:
                cv2.imwrite("mask_debug.jpg", mask)
                last_debug = time.time()

            for event in sense.stick.get_events():
                if event.action != "pressed":
                    continue
                if event.direction == "right":
                    index = (index + 1) % len(COLORS)
                    print("  추적 색:", COLORS[index][0])
                elif event.direction == "left":
                    index = (index - 1) % len(COLORS)
                    print("  추적 색:", COLORS[index][0])
                elif event.direction == "down":
                    return

            if _LIMIT and time.time() - start > _LIMIT:
                return
            time.sleep(0.05)
    finally:
        sense.clear()
        cap.release()
        print("종료했습니다.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n중단했습니다.")
