#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
7번 · 손짓 제스처 DJ
=====================================================================
화면을 만지지 않고 손을 휘둘러 곡을 넘깁니다.
  왼쪽에서 휘두르기 → 이전 곡      오른쪽에서 휘두르기 → 다음 곡
  Sense HAT 앞뒤로 기울이기        → 볼륨 조절 (LED가 VU미터)

준비: music/ 폴더에 wav 또는 mp3 파일을 3개 이상 넣어두세요.
      없으면 프로그램이 삐- 소리 파일 3개를 자동으로 만들어 씁니다.

실행:  python3 07_gesture_dj.py
종료:  조이스틱 아래쪽 누르기  또는  Ctrl+C
"""
import glob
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

WAVE_SENSITIVITY = 0.03    # 손짓으로 인정할 화면 변화량. 반응이 둔하면 줄이세요
GESTURE_GAP = 1.2          # 한 번 인식하면 몇 초 쉴지
MAX_VOLUME = 40            # 볼륨 상한(%). 교실 소음 규칙 — 집에서는 올려도 됩니다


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
SPEAKER_CARD = SPEAKER.split(":")[1].split(",")[0] if SPEAKER else None


def make_demo_track(path, freq):
    """music 폴더가 비었을 때 쓸 연습용 소리 파일."""
    rate, seconds, volume = 44100, 4.0, 0.3
    frames = bytearray()
    total = int(rate * seconds)
    for i in range(total):
        wobble = 1 + 0.02 * math.sin(2 * math.pi * 3 * i / rate)
        fade = min(1.0, min(i, total - i) / (rate * 0.1))
        frames += struct.pack("<h", int(32767 * volume * fade *
                                        math.sin(2 * math.pi * freq * wobble * i / rate)))
    with wave.open(path, "w") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(bytes(frames))


def load_tracks():
    os.makedirs("music", exist_ok=True)
    tracks = sorted(glob.glob("music/*.wav") + glob.glob("music/*.mp3"))
    if tracks:
        return tracks
    print("music/ 폴더가 비어 있어 연습용 소리 3개를 만듭니다.")
    for index, freq in enumerate((392, 494, 587), start=1):
        path = "music/demo%d.wav" % index
        if not os.path.exists(path):
            make_demo_track(path, freq)
    return sorted(glob.glob("music/*.wav"))


class Player:
    def __init__(self, tracks):
        self.tracks = tracks
        self.index = 0
        self.proc = None
        self.started = 0.0
        self.fast_ends = 0          # 켜자마자 꺼진(=재생 실패) 횟수
        self.broken_warned = False

    def play(self):
        self.stop()
        if not SPEAKER:
            print("  (스피커 없음) 지금 곡:", os.path.basename(self.tracks[self.index]))
            return
        path = self.tracks[self.index]
        command = (["mpg123", "-q", "-a", SPEAKER, path] if path.endswith(".mp3")
                   else ["aplay", "-q", "-D", SPEAKER, path])
        try:
            self.proc = subprocess.Popen(command)
            self.started = time.time()
        except FileNotFoundError:
            print("[주의] %s 명령이 없습니다.  sudo apt install %s"
                  % (command[0], "mpg123" if command[0] == "mpg123" else "alsa-utils"))
            self.proc = None
            return
        print("  ▶ %d/%d  %s" % (self.index + 1, len(self.tracks),
                                 os.path.basename(path)))

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        self.proc = None

    def next(self, step):
        self.index = (self.index + step) % len(self.tracks)
        self.play()

    def finished(self):
        """곡이 끝났는지. 재생이 계속 실패하면 그만 시도합니다 (콘솔 도배 방지)."""
        if not SPEAKER or self.proc is None:
            return False
        if self.proc.poll() is None:
            return False                        # 아직 재생 중
        if time.time() - self.started < 1.0:    # 켜자마자 꺼짐 = 재생 실패
            self.fast_ends += 1
            if self.fast_ends >= 3:
                if not self.broken_warned:
                    print("[주의] 소리 재생이 계속 실패합니다. aplay -l 로 장치를 확인하세요.")
                    self.broken_warned = True
                return False                    # 더 이상 시도하지 않음
            return True
        self.fast_ends = 0
        return True


def set_volume(percent):
    """USB 스피커 볼륨을 %로 맞춥니다. 컨트롤 이름은 장치마다 달라서 여러 개 시도합니다."""
    if not SPEAKER_CARD:
        return
    for control in ("PCM", "Master", "Speaker", "Headphone"):
        result = subprocess.run(
            ["amixer", "-c", SPEAKER_CARD, "sset", control, "%d%%" % percent],
            capture_output=True)
        if result.returncode == 0:
            return control
    return None


def vu_meter(sense, percent):
    filled = int(round(percent / 100 * 8))
    pixels = []
    for y in range(8):
        row_from_bottom = 8 - y
        if row_from_bottom <= filled:
            colour = (200, 40, 0) if row_from_bottom >= 7 else (0, 170, 60)
        else:
            colour = (0, 0, 0)
        pixels.extend([colour] * 8)
    sense.set_pixels(pixels)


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

    player = Player(load_tracks())
    player.play()

    volume = 30
    set_volume(volume)
    print("손을 화면 왼쪽/오른쪽에서 휘두르세요. 보드를 기울이면 볼륨. (조이스틱 아래 = 종료)")

    prev_gray = None
    last_gesture = 0.0
    start = time.time()
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.2)
                continue
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            gray = cv2.GaussianBlur(gray, (15, 15), 0)

            now = time.time()
            if prev_gray is not None and now - last_gesture > GESTURE_GAP:
                diff = cv2.absdiff(prev_gray, gray).astype(np.float32)
                half = diff.shape[1] // 2
                left = float(diff[:, :half].mean()) / 255
                right = float(diff[:, half:].mean()) / 255
                if max(left, right) > WAVE_SENSITIVITY:
                    if left > right * 1.4:
                        print("  ← 왼쪽 손짓: 이전 곡")
                        player.next(-1)
                        last_gesture = now
                    elif right > left * 1.4:
                        print("  → 오른쪽 손짓: 다음 곡")
                        player.next(+1)
                        last_gesture = now
            prev_gray = gray

            # 앞뒤 기울기로 볼륨 (평평 = 절반, 상한 MAX_VOLUME — 교실 규칙)
            tilt = float(sense.get_accelerometer_raw()["y"])
            ratio = max(0.0, min(1.0, tilt + 0.5))
            target = int(ratio * MAX_VOLUME)
            if abs(target - volume) >= 3:
                volume = target
                set_volume(volume)
            vu_meter(sense, volume / MAX_VOLUME * 100)   # 막대는 상한 기준으로 가득 차게

            if player.finished():
                player.next(+1)                # 곡이 끝나면 자동으로 다음 곡

            for event in sense.stick.get_events():
                if event.action == "pressed" and event.direction == "down":
                    return
            if _LIMIT and time.time() - start > _LIMIT:
                return
            time.sleep(0.08)
    finally:
        player.stop()
        sense.clear()
        cap.release()
        print("종료했습니다.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n중단했습니다.")
