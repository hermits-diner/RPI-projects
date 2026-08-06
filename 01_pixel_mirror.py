#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
1번 · 8x8 픽셀 거울
=====================================================================
웹캠에 비친 장면이 Sense HAT LED에 실시간으로 나타납니다.
카메라 앞에 색종이를 대면 스피커가 "빨간색" 하고 말해줍니다.

실행:  python3 01_pixel_mirror.py
종료:  조이스틱 가운데 누르기  또는  Ctrl+C
"""
import hashlib
import os
import re
import subprocess
import sys
import time

try:
    import numpy as np
    import cv2
except ImportError:
    sys.exit("OpenCV/numpy가 없습니다.  sudo apt install python3-opencv python3-numpy")
try:
    from sense_hat import SenseHat
except ImportError:
    sys.exit("Sense HAT 라이브러리가 없습니다.  sudo apt install sense-hat  후 재부팅하세요.")

_LIMIT = float(os.environ.get("DEMO_SECONDS", "0"))   # 자동 테스트용. 평소엔 무시됩니다.


# ── 오디오 ────────────────────────────────────────────────────────────
def find_audio(cmd, keywords):
    """aplay -l / arecord -l 을 읽어 쓸 장치를 고릅니다. 없으면 None."""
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


def say(text):
    """한국어로 말합니다. 같은 문장은 mp3를 재사용해서 빠릅니다."""
    print("[음성]", text)
    if not SPEAKER:
        return
    path = "/tmp/tts_%s.mp3" % hashlib.md5(text.encode("utf-8")).hexdigest()[:12]
    if not os.path.exists(path):
        try:
            from gtts import gTTS
            gTTS(text=text, lang="ko").save(path)
        except Exception as error:
            print("   (음성 만들기 실패: %s — 인터넷 확인)" % error)
            return
    try:
        subprocess.Popen(["mpg123", "-q", "-a", SPEAKER, path])
    except FileNotFoundError:
        print("   (mpg123이 없습니다.  sudo apt install mpg123)")


# ── 색 이름 ───────────────────────────────────────────────────────────
KOREAN = {"red": "빨간색", "green": "초록색", "blue": "파란색", "yellow": "노란색",
          "cyan": "하늘색", "magenta": "분홍색", "white": "흰색"}


def color_name(rgb):
    r, g, b = (int(v) for v in rgb)
    brightness = (r + g + b) / 3
    if brightness > 215:
        return "white"
    if brightness < 45 or (abs(r - g) < 18 and abs(g - b) < 18):
        return None                      # 검정·회색은 말하지 않습니다
    if r > g + 45 and r > b + 45:
        return "red"
    if g > r + 45 and g > b + 45:
        return "green"
    if b > r + 45 and b > g + 45:
        return "blue"
    if r > 150 and g > 150 and b < 120:
        return "yellow"
    if g > 150 and b > 150 and r < 120:
        return "cyan"
    if r > 150 and b > 150 and g < 120:
        return "magenta"
    return None


# ── 본체 ──────────────────────────────────────────────────────────────
def main():
    sense = SenseHat()
    sense.low_light = True

    cap = cv2.VideoCapture(0, cv2.CAP_V4L2)
    if not cap.isOpened():
        sys.exit("웹캠을 열지 못했습니다. USB를 다시 꽂고  ls /dev/video*  로 확인하세요.")
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    for _ in range(5):                   # 자동 노출이 잡힐 때까지
        cap.read()

    print("픽셀 거울 시작. 조이스틱 가운데를 누르면 끝납니다.")
    if not SPEAKER:
        print("[주의] 스피커를 찾지 못했습니다. 소리 없이 진행합니다.")

    last_name = None
    start = time.time()
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                print("프레임을 읽지 못했습니다. 다시 시도합니다.")
                time.sleep(0.2)
                continue

            # 8x8로 줄여 LED에 (거울처럼 좌우 뒤집기, OpenCV는 BGR이라 RGB로 변환)
            small = cv2.resize(frame, (8, 8), interpolation=cv2.INTER_AREA)
            rgb = small[:, ::-1][..., ::-1]
            sense.set_pixels([tuple(int(v) for v in px) for row in rgb for px in row])

            # 화면 가운데 색 읽기 (작은 사각형의 평균이라 덜 튑니다)
            h, w = frame.shape[:2]
            patch = frame[h // 2 - 20:h // 2 + 20, w // 2 - 20:w // 2 + 20]
            center = patch.reshape(-1, 3).mean(axis=0)[::-1]     # BGR -> RGB
            name = color_name(center)
            if name and name != last_name:
                say(KOREAN[name])
                last_name = name
            elif name is None:
                last_name = None

            for event in sense.stick.get_events():
                if event.action == "pressed" and event.direction == "middle":
                    return
            if _LIMIT and time.time() - start > _LIMIT:
                return
            time.sleep(0.15)
    finally:
        sense.clear()
        cap.release()
        print("종료했습니다.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n중단했습니다.")
