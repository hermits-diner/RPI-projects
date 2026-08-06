#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
3번 · 날씨 브리핑 스테이션
=====================================================================
LED에 지금 온도를 막대그래프로 보여줍니다.
조이스틱 가운데를 누르면 "지금 온도는 26도, 습도는 45퍼센트입니다" 라고 말합니다.
1분마다 weather.csv에 기록하고, 10분마다 사진을 한 장 찍습니다.

※ Sense HAT 온도는 CPU 열 때문에 6~8도 높게 나옵니다. 아래에서 보정합니다.

실행:  python3 03_weather_station.py
종료:  조이스틱 아래쪽 누르기  또는  Ctrl+C
"""
import csv
import hashlib
import os
import re
import subprocess
import sys
import time

try:
    import cv2
except ImportError:
    cv2 = None            # 카메라 없이도 나머지는 동작합니다
try:
    from sense_hat import SenseHat
except ImportError:
    sys.exit("Sense HAT 라이브러리가 없습니다.  sudo apt install sense-hat  후 재부팅하세요.")

_LIMIT = float(os.environ.get("DEMO_SECONDS", "0"))

TEMP_MIN, TEMP_MAX = 15, 35      # LED 막대그래프의 아래/위 기준 온도
CPU_FACTOR = 1.5                 # 보정 세기. 온도계와 비교해서 직접 조정해 보세요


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


def say(text):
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
        subprocess.run(["mpg123", "-q", "-a", SPEAKER, path])
    except FileNotFoundError:
        print("   (mpg123이 없습니다.  sudo apt install mpg123)")


def cpu_temperature():
    """라즈베리파이 CPU 온도(℃). 못 읽으면 0."""
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            return int(f.read()) / 1000
    except (OSError, ValueError):
        return 0.0


def real_temperature(sense):
    """CPU 열을 빼서 실제에 가까운 온도를 구합니다."""
    sensor = (sense.get_temperature_from_humidity() +
              sense.get_temperature_from_pressure()) / 2
    cpu = cpu_temperature()
    if cpu <= 0:
        return sensor
    return sensor - (cpu - sensor) / CPU_FACTOR


def bar_graph(sense, value, low, high, colour):
    """값을 8x8 세로 막대그래프로 그립니다."""
    ratio = 0.0 if high == low else (value - low) / (high - low)
    filled = int(round(max(0.0, min(1.0, ratio)) * 8))
    pixels = []
    for y in range(8):                       # y=0이 맨 위
        lit = (8 - y) <= filled              # 아래에서부터 채웁니다
        pixels.extend([colour if lit else (0, 0, 0)] * 8)
    sense.set_pixels(pixels)


def main():
    sense = SenseHat()
    sense.low_light = True

    camera = None
    if cv2 is not None:
        camera = cv2.VideoCapture(0, cv2.CAP_V4L2)
        if camera.isOpened():
            camera.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            for _ in range(5):                # 자동 노출이 잡힐 때까지
                camera.read()
        else:
            camera.release()
            camera = None
            print("[주의] 웹캠을 열지 못했습니다. 사진 없이 진행합니다.")

    os.makedirs("photos", exist_ok=True)
    new_file = not os.path.exists("weather.csv")
    # 새 파일이면 BOM을 넣어 윈도우 엑셀에서도 한글이 안 깨지게 합니다
    log = open("weather.csv", "a", newline="",
               encoding="utf-8-sig" if new_file else "utf-8")
    writer = csv.writer(log)
    if new_file:
        writer.writerow(["시각", "온도(보정)", "온도(센서)", "습도", "기압"])

    print("날씨 스테이션 시작.")
    print("  조이스틱 가운데 = 지금 날씨 말해주기 / 아래 = 종료")

    start = time.time()
    last_log = 0.0
    last_photo = 0.0
    try:
        while True:
            now = time.time()
            temperature = real_temperature(sense)
            raw = sense.get_temperature()
            humidity = sense.get_humidity()
            pressure = sense.get_pressure()

            colour = (0, 120, 255) if temperature < 20 else \
                     (0, 200, 80) if temperature < 27 else (255, 80, 0)
            bar_graph(sense, temperature, TEMP_MIN, TEMP_MAX, colour)

            if now - last_log >= 60:
                writer.writerow([time.strftime("%Y-%m-%d %H:%M:%S"),
                                 round(temperature, 1), round(raw, 1),
                                 round(humidity, 1), round(pressure, 1)])
                log.flush()
                last_log = now
                print("  기록: %.1f℃ (센서 %.1f℃) / 습도 %.0f%% / 기압 %.0fhPa"
                      % (temperature, raw, humidity, pressure))

            if camera is not None and now - last_photo >= 600:
                for _ in range(5):            # 버퍼의 옛 프레임 버리기 (10분 전 장면 방지)
                    camera.read()
                ok, frame = camera.read()
                if ok:
                    name = "photos/timelapse_%s.jpg" % time.strftime("%Y%m%d_%H%M%S")
                    cv2.imwrite(name, frame)
                    print("  사진 저장:", name)
                last_photo = now

            for event in sense.stick.get_events():
                if event.action != "pressed":
                    continue
                if event.direction == "middle":
                    say("지금 온도는 %d도, 습도는 %d 퍼센트입니다"
                        % (round(temperature), round(humidity)))
                elif event.direction == "down":
                    return

            if _LIMIT and time.time() - start > _LIMIT:
                return
            time.sleep(1.0)
    finally:
        log.close()
        sense.clear()
        if camera is not None:
            camera.release()
        print("종료했습니다. weather.csv 를 확인하세요.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n중단했습니다.")
