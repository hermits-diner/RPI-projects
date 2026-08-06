#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
5번 · 웃음 감지 감정 거울
=====================================================================
카메라를 보면 LED에 표정이 뜹니다. 웃으면 노란 웃는 얼굴 + 소리 + 점수 +1.
10점을 모으면 축하 소리가 나고 기념 사진이 찍힙니다.

※ 웃음 검출은 오탐이 많습니다. 무표정인데 웃는다고 나오면
   아래 SMILE_NEIGHBORS 숫자를 키우세요 (20 → 25 → 30 ...).

실행:  python3 05_smile_mirror.py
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

# ── 여기 숫자를 바꿔가며 실험해 보세요 ────────────────────────────────
SMILE_NEIGHBORS = 22     # 클수록 깐깐해짐(오탐 줄어듦). 20~35 사이에서 조정
SMILE_SCALE = 1.7        # 클수록 빠르지만 놓치기 쉬움
GOAL = 10                # 몇 점 모으면 축하할지
SCORE_GAP = 1.0          # 점수를 연속으로 올리지 않기 위한 간격(초)

SMILE = """
........
.##..##.
.##..##.
........
#......#
.#....#.
..####..
........
"""
NEUTRAL = """
........
.##..##.
.##..##.
........
........
.######.
........
........
"""
NOFACE = """
........
..#..#..
..#..#..
........
...##...
..####..
...##...
........
"""


def pattern(art, on, off=(0, 0, 0)):
    rows = [line.strip() for line in art.strip().splitlines()]
    pixels = []
    for y in range(8):
        row = rows[y] if y < len(rows) else ""
        for x in range(8):
            pixels.append(on if x < len(row) and row[x] != "." else off)
    return pixels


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


def tone(path, notes, volume=0.35):
    """(주파수, 길이) 목록으로 소리 파일을 만듭니다."""
    rate, frames = 44100, bytearray()
    for freq, seconds in notes:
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


DING = "/tmp/smile_ding.wav"
FANFARE = "/tmp/smile_fanfare.wav"


def play(path, notes):
    if not SPEAKER:
        return
    if not os.path.exists(path):
        tone(path, notes)
    subprocess.Popen(["aplay", "-q", "-D", SPEAKER, path])


def load_cascade(name):
    """haarcascade 파일을 찾아서 불러옵니다."""
    candidates = []
    if hasattr(cv2, "data"):
        candidates.append(os.path.join(cv2.data.haarcascades, name))
    candidates += ["/usr/share/opencv4/haarcascades/" + name,
                   "/usr/share/opencv/haarcascades/" + name]
    for path in candidates:
        if os.path.exists(path):
            cascade = cv2.CascadeClassifier(path)
            if not cascade.empty():
                return cascade
    sys.exit("%s 를 찾지 못했습니다.  sudo apt install opencv-data" % name)


def main():
    sense = SenseHat()
    sense.low_light = True

    faces_cascade = load_cascade("haarcascade_frontalface_default.xml")
    smile_cascade = load_cascade("haarcascade_smile.xml")

    cap = cv2.VideoCapture(0, cv2.CAP_V4L2)
    if not cap.isOpened():
        sys.exit("웹캠을 열지 못했습니다. USB를 다시 꽂고  ls /dev/video*  로 확인하세요.")
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    for _ in range(5):
        cap.read()

    os.makedirs("photos", exist_ok=True)
    print("감정 거울 시작. 카메라를 보고 웃어보세요. (조이스틱 아래 = 종료)")

    score = 0
    last_score_time = 0.0
    start = time.time()
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.2)
                continue

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            gray = cv2.equalizeHist(gray)
            faces = faces_cascade.detectMultiScale(gray, 1.2, 5, minSize=(80, 80))

            if len(faces) == 0:
                sense.set_pixels(pattern(NOFACE, (70, 70, 90)))
            else:
                x, y, w, h = faces[0]
                # 입은 얼굴 아래쪽 절반에 있습니다. 거기서만 찾으면 오탐이 줄어듭니다.
                roi = gray[y + h // 2: y + h, x: x + w]
                smiles = smile_cascade.detectMultiScale(
                    roi, SMILE_SCALE, SMILE_NEIGHBORS, minSize=(max(20, w // 5),) * 2)
                smiling = len(smiles) > 0

                if smiling:
                    sense.set_pixels(pattern(SMILE, (255, 220, 0)))
                    now = time.time()
                    if now - last_score_time > SCORE_GAP:
                        score += 1
                        last_score_time = now
                        play(DING, [(880, 0.08), (1320, 0.10)])
                        print("  웃음! 점수 %d / %d" % (score, GOAL))
                        if score >= GOAL:
                            play(FANFARE, [(523, .12), (659, .12), (784, .12), (1047, .3)])
                            name = "photos/smile_%s.jpg" % time.strftime("%Y%m%d_%H%M%S")
                            cv2.imwrite(name, frame)
                            print("  축하합니다! 기념 사진:", name)
                            sense.show_message("%d" % GOAL, text_colour=[255, 220, 0])
                            score = 0
                else:
                    sense.set_pixels(pattern(NEUTRAL, (110, 110, 120)))

            for event in sense.stick.get_events():
                if event.action == "pressed" and event.direction == "down":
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
