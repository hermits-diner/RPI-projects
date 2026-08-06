#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
4번 · 움직임 감지 CCTV
=====================================================================
조이스틱 가운데를 눌러 경비 모드를 켜면 LED가 초록으로 천천히 깜빡입니다.
카메라 앞에서 움직임이 감지되면 경광등이 번쩍이고 사이렌이 울리며
침입자 사진이 intruder/ 폴더에 저장됩니다.

실행:  python3 04_motion_cctv.py
종료:  조이스틱 아래쪽 누르기  또는  Ctrl+C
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

SENSITIVITY = 0.02      # 화면의 몇 %가 변하면 침입으로 볼지 (0.02 = 2%)
ALARM_GAP = 5.0         # 한 번 울리면 몇 초 동안 다시 울리지 않을지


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


def make_siren(path):
    """올라갔다 내려오는 사이렌 wav를 만듭니다."""
    rate, seconds, volume = 44100, 1.4, 0.35
    frames = bytearray()
    total = int(rate * seconds)
    phase = 0.0
    for i in range(total):
        t = i / total
        freq = 600 + 500 * math.sin(2 * math.pi * 1.5 * t)     # 주파수가 오르내림
        phase += 2 * math.pi * freq / rate
        fade = min(1.0, min(i, total - i) / (rate * 0.02))
        frames += struct.pack("<h", int(32767 * volume * fade * math.sin(phase)))
    with wave.open(path, "w") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(bytes(frames))


SIREN = "/tmp/siren.wav"


def play_siren():
    if not SPEAKER:
        return
    if not os.path.exists(SIREN):
        make_siren(SIREN)
    subprocess.Popen(["aplay", "-q", "-D", SPEAKER, SIREN])


def police_light(sense, cycles=4):
    """왼쪽 빨강 / 오른쪽 파랑 경광등."""
    left = [(255, 0, 0) if x < 4 else (0, 0, 0) for _ in range(8) for x in range(8)]
    right = [(0, 0, 0) if x < 4 else (0, 0, 255) for _ in range(8) for x in range(8)]
    for _ in range(cycles):
        sense.set_pixels(left)
        time.sleep(0.12)
        sense.set_pixels(right)
        time.sleep(0.12)


def motion_score(prev_gray, gray):
    """두 화면이 얼마나 다른지 0.0~1.0 으로."""
    diff = cv2.absdiff(prev_gray, gray)
    _, mask = cv2.threshold(diff, 25, 255, cv2.THRESH_BINARY)
    mask = cv2.dilate(mask, None, iterations=2)
    return float(np.count_nonzero(mask)) / mask.size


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

    os.makedirs("intruder", exist_ok=True)
    if SPEAKER and not os.path.exists(SIREN):
        make_siren(SIREN)          # 첫 경보 때 1초쯤 버벅이지 않게 미리 만들어 둠
    print("CCTV 시작.  조이스틱 가운데 = 경비 켜기/끄기,  아래 = 종료")

    armed = False
    prev_gray = None
    last_alarm = 0.0
    blink = 0
    start = time.time()
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.2)
                continue

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            gray = cv2.GaussianBlur(gray, (21, 21), 0)   # 조명 흔들림 무시

            if armed:
                if prev_gray is not None:
                    score = motion_score(prev_gray, gray)
                    now = time.time()
                    if score > SENSITIVITY and now - last_alarm > ALARM_GAP:
                        last_alarm = now
                        stamp = time.strftime("%Y%m%d_%H%M%S")
                        path = "intruder/intruder_%s.jpg" % stamp
                        cv2.imwrite(path, frame)
                        print("  침입 감지! (변화 %.1f%%)  저장: %s" % (score * 100, path))
                        play_siren()
                        police_light(sense)
                    else:
                        blink += 1
                        sense.clear((0, 60, 0) if blink % 10 < 5 else (0, 0, 0))
                prev_gray = gray
            else:
                prev_gray = None
                sense.clear()

            for event in sense.stick.get_events():
                if event.action != "pressed":
                    continue
                if event.direction == "middle":
                    armed = not armed
                    print("경비 모드:", "켜짐" if armed else "꺼짐")
                    sense.show_letter("O" if armed else "X",
                                      text_colour=[0, 255, 0] if armed else [255, 0, 0])
                    time.sleep(0.6)
                    sense.clear()
                elif event.direction == "down":
                    return

            if _LIMIT and time.time() - start > _LIMIT:
                return
            time.sleep(0.1)
    finally:
        sense.clear()
        cap.release()
        print("종료했습니다. intruder/ 폴더를 확인하세요.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n중단했습니다.")
