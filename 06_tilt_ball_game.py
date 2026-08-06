#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
6번 · 기울여서 공 굴리기 게임
=====================================================================
보드를 기울이면 LED 위의 흰 공이 굴러갑니다.
초록 목표에 넣으면 점수 +1, 빨간 벽에 닿으면 실패음과 함께
웹캠이 그 순간 표정을 fail/ 폴더에 찍어 둡니다. 제한 시간 60초.

※ 기울이는 방향과 공이 가는 방향이 반대면 아래 TILT_X / TILT_Y 부호를 바꾸세요.

실행:  python3 06_tilt_ball_game.py
종료:  조이스틱 아래쪽 누르기  또는  Ctrl+C
"""
import math
import os
import random
import re
import struct
import subprocess
import sys
import time
import wave

try:
    import cv2
except ImportError:
    cv2 = None            # 카메라 없이도 게임은 됩니다
try:
    from sense_hat import SenseHat
except ImportError:
    sys.exit("Sense HAT 라이브러리가 없습니다.  sudo apt install sense-hat  후 재부팅하세요.")

_LIMIT = float(os.environ.get("DEMO_SECONDS", "0"))

TILT_X = 1.0        # 부호를 -1.0 으로 바꾸면 좌우가 뒤집힙니다
TILT_Y = -1.0       # 부호를 1.0 으로 바꾸면 위아래가 뒤집힙니다
SPEED = 0.55        # 공이 너무 빠르면 줄이세요
GAME_SECONDS = 60
WALL_COUNT = 3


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


SOUNDS = {
    "goal": ("/tmp/ball_goal.wav", [(784, .09), (1047, .16)]),
    "fail": ("/tmp/ball_fail.wav", [(320, .14), (200, .24)]),
    "over": ("/tmp/ball_over.wav", [(523, .12), (659, .12), (784, .12), (1047, .3)]),
}


def play(kind):
    if not SPEAKER:
        return
    path, notes = SOUNDS[kind]
    if not os.path.exists(path):
        tone(path, notes)
    subprocess.Popen(["aplay", "-q", "-D", SPEAKER, path])


def new_layout(ball):
    """공과 겹치지 않게 목표와 벽을 새로 놓습니다.

    맨 아랫줄(y=7)은 남은 시간 막대가 그려지는 줄이라 비워둡니다.
    거기에 벽을 놓으면 시간 막대에 가려 '보이지 않는 벽'이 됩니다.
    """
    spots = [(x, y) for x in range(8) for y in range(7) if (x, y) != ball]
    random.shuffle(spots)
    goal = spots.pop()
    walls = set(spots[:WALL_COUNT])
    return goal, walls


def main():
    sense = SenseHat()
    sense.low_light = True

    camera = None
    if cv2 is not None:
        camera = cv2.VideoCapture(0, cv2.CAP_V4L2)
        if camera.isOpened():
            camera.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            for _ in range(3):
                camera.read()
        else:
            camera.release()
            camera = None
            print("[주의] 웹캠을 열지 못했습니다. 실패 사진 없이 진행합니다.")

    os.makedirs("fail", exist_ok=True)

    sense.show_message("GO", scroll_speed=0.06, text_colour=[0, 255, 0])
    x, y = 3.5, 3.5
    goal, walls = new_layout((4, 4))
    score = 0
    start = time.time()
    print("게임 시작! %d초 동안 초록 칸에 공을 넣으세요. (조이스틱 아래 = 종료)" % GAME_SECONDS)

    try:
        while True:
            elapsed = time.time() - start
            if elapsed > GAME_SECONDS or (_LIMIT and elapsed > _LIMIT):
                break

            acc = sense.get_accelerometer_raw()
            x += TILT_X * float(acc["x"]) * SPEED
            y += TILT_Y * float(acc["y"]) * SPEED
            x = max(0.0, min(7.0, x))
            y = max(0.0, min(7.0, y))
            cell = (int(round(x)), int(round(y)))

            pixels = [(0, 0, 0)] * 64
            for wall in walls:
                pixels[wall[1] * 8 + wall[0]] = (140, 0, 0)
            pixels[goal[1] * 8 + goal[0]] = (0, 180, 0)
            # 맨 아랫줄은 남은 시간 막대
            left = int(round((1 - elapsed / GAME_SECONDS) * 8))
            for i in range(8):
                if i < left:
                    pixels[7 * 8 + i] = (0, 0, 90)
            pixels[cell[1] * 8 + cell[0]] = (255, 255, 255)
            sense.set_pixels(pixels)

            if cell == goal:
                score += 1
                play("goal")
                print("  들어갔다! 점수 %d" % score)
                goal, walls = new_layout(cell)
            elif cell in walls:
                play("fail")
                print("  벽에 부딪혔습니다. 다시 시작.")
                if camera is not None:
                    for _ in range(2):     # 버퍼의 옛 프레임 버리고 '지금' 표정 찍기
                        camera.read()
                    ok, frame = camera.read()
                    if ok:
                        name = "fail/fail_%s.jpg" % time.strftime("%Y%m%d_%H%M%S")
                        cv2.imwrite(name, frame)
                        print("    인증샷:", name)
                x, y = 3.5, 3.5
                goal, walls = new_layout((4, 4))
                time.sleep(0.6)

            for event in sense.stick.get_events():
                if event.action == "pressed" and event.direction == "down":
                    return
            time.sleep(0.05)

        play("over")
        print("게임 끝! 최종 점수 %d점" % score)
        sense.show_message("%d" % score, scroll_speed=0.08, text_colour=[255, 220, 0])
    finally:
        sense.clear()
        if camera is not None:
            camera.release()
        print("종료했습니다.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n중단했습니다.")
