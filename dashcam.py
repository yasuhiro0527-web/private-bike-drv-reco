#!/usr/bin/env python3
import RPi.GPIO as GPIO
import subprocess
import time
import os
import glob
import spidev
from datetime import datetime
from PIL import Image, ImageDraw, ImageFont

# --- ピン設定 ---
LED_PIN = 18           # 録画中LED
BTN_EVENT_PIN = 21     # KEY1: イベント保護ボタン
BTN_SHUTDOWN_PIN = 20  # KEY2: シャットダウンボタン (GPIO 20)

# --- フォルダ設定 ---
BASE_DIR = os.path.expanduser("~/videos")
NORMAL_DIR = os.path.join(BASE_DIR, "normal")
EVENT_DIR = os.path.join(BASE_DIR, "event")

os.makedirs(NORMAL_DIR, exist_ok=True)
os.makedirs(EVENT_DIR, exist_ok=True)

# --- パラメータ設定 ---
REC_TIME = 60          # 1本の録画時間（秒）
MAX_NORMAL_FILES = 20  # normalフォルダに残す最大ファイル数
SHUTDOWN_HOLD_TIME = 1.5 # シャットダウン長押し時間（秒）

# --- GPIO初期化 ---
GPIO.setmode(GPIO.BCM)
GPIO.setup(LED_PIN, GPIO.OUT)
GPIO.setup(BTN_EVENT_PIN, GPIO.IN, pull_up_down=GPIO.PUD_UP)
GPIO.setup(BTN_SHUTDOWN_PIN, GPIO.IN, pull_up_down=GPIO.PUD_UP)

# --- 液晶表示用ドライバークラス ---
class ST7789_LCD:
    def __init__(self, dc=25, rst=27, bl=13):
        self.dc = dc
        self.rst = rst
        self.bl = bl
        self.width = 240
        self.height = 240
        
        GPIO.setup(self.dc, GPIO.OUT)
        GPIO.setup(self.rst, GPIO.OUT)
        GPIO.setup(self.bl, GPIO.OUT)
        GPIO.output(self.bl, GPIO.HIGH)
        
        self.spi = spidev.SpiDev()
        self.spi.open(0, 0)
        self.spi.max_speed_hz = 40000000
        self.spi.mode = 0b00
        
    def command(self, cmd):
        GPIO.output(self.dc, GPIO.LOW)
        self.spi.writebytes([cmd])

    def data(self, val):
        GPIO.output(self.dc, GPIO.HIGH)
        if isinstance(val, int):
            self.spi.writebytes([val])
        else:
            self.spi.writebytes(val)

    def reset(self):
        GPIO.output(self.rst, GPIO.HIGH)
        time.sleep(0.01)
        GPIO.output(self.rst, GPIO.LOW)
        time.sleep(0.01)
        GPIO.output(self.rst, GPIO.HIGH)
        time.sleep(0.05)

    def init(self):
        self.reset()
        self.command(0x01) # SWRESET
        time.sleep(0.15)
        self.command(0x11) # SLPOUT
        time.sleep(0.12)
        self.command(0x3A) # COLMOD
        self.data(0x05)    # 16bit(RGB565)
        self.command(0x36) # MADCTL
        self.data(0x70)    # 画面回転
        
        # 液晶のネガ/ポジ反転（黒地制御）
        self.command(0x21) # INVON
        
        self.command(0x29) # DISPON
        time.sleep(0.05)

    def display(self, image):
        self.command(0x2A)
        self.data([0x00, 0x00, 0x00, 0xEF])
        self.command(0x2B)
        self.data([0x00, 0x00, 0x00, 0xEF])
        self.command(0x2C)
        
        img = image.convert('RGB')
        pixels = list(img.getdata())
        raw_data = []
        
        for r, g, b in pixels:
            rgb565 = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
            raw_data.append((rgb565 >> 8) & 0xFF)
            raw_data.append(rgb565 & 0xFF)
            
        GPIO.output(self.dc, GPIO.HIGH)
        chunk_size = 4096
        for i in range(0, len(raw_data), chunk_size):
            self.spi.writebytes(raw_data[i:i + chunk_size])

# 液晶初期化
lcd = None
try:
    lcd = ST7789_LCD()
    lcd.init()
    print("[LCD] 液晶ディスプレイ準備完了")
except Exception as e:
    print(f"[LCD ERROR] 画面初期化失敗: {e}")

# フォント設定
try:
    font_large = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 26)
    font_medium = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 20)
    font_small = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 16)
except:
    font_large = ImageFont.load_default(size=26)
    font_medium = ImageFont.load_default(size=20)
    font_small = ImageFont.load_default(size=16)

def draw_raspi_logo():
    if lcd is None:
        return
    img = Image.new("RGB", (240, 240), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, 240, 240), fill=(0, 0, 0))
    
    # 葉っぱ（緑）
    draw.polygon([(120, 40), (100, 25), (120, 60)], fill=(0, 200, 0))
    draw.polygon([(120, 40), (140, 25), (120, 60)], fill=(0, 200, 0))
    
    # 実（赤）
    berries = [
        (120, 80, 25), (95, 100, 22), (145, 100, 22),
        (80, 130, 22), (120, 125, 25), (160, 130, 22),
        (95, 155, 22), (145, 155, 22), (120, 175, 22)
    ]
    for x, y, r in berries:
        draw.ellipse((x - r, y - r, x + r, y + r), fill=(225, 10, 60))

    draw.text((35, 195), "Raspberry Pi", font=font_medium, fill=(255, 255, 255))
    draw.text((65, 218), "DASHCAM", font=font_small, fill=(0, 255, 255))
    draw.rectangle((2, 2, 238, 238), outline=(225, 10, 60), width=3)
    
    lcd.display(img)
    time.sleep(2.5)

def update_lcd_status(status_text, filename="", is_event=False, is_shutdown=False):
    if lcd is None:
        return
    try:
        img = Image.new("RGB", (240, 240), (0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw.rectangle((0, 0, 240, 240), fill=(0, 0, 0))
        
        if is_shutdown:
            draw.rectangle((5, 5, 235, 235), outline=(255, 0, 0), width=5)
            draw.text((20, 70), "SHUTDOWN...", font=font_large, fill=(255, 0, 0))
            draw.text((30, 130), "Safe to Power Off", font=font_small, fill=(255, 255, 255))
            lcd.display(img)
            return

        color = (255, 0, 0) if not is_event else (255, 255, 0)
        draw.ellipse((12, 12, 36, 36), fill=color)
        
        status_label = "EVENT" if is_event else "REC"
        status_color = (255, 255, 0) if is_event else (0, 255, 0)
        draw.text((45, 10), status_label, font=font_large, fill=status_color)
        
        draw.line((10, 48, 230, 48), fill=(80, 80, 80), width=2)
        
        now = datetime.now().strftime("%H:%M:%S")
        draw.text((15, 60), "TIME", font=font_small, fill=(150, 150, 150))
        draw.text((15, 82), now, font=font_large, fill=(255, 255, 255))
        
        if filename:
            clean_fname = os.path.basename(filename)
            draw.text((15, 130), "FILE:", font=font_small, fill=(150, 150, 150))
            if "_" in clean_fname:
                parts = clean_fname.replace("rec_", "").replace(".mp4", "").split("_")
                if len(parts) == 2:
                    draw.text((15, 152), parts[0], font=font_medium, fill=(0, 255, 255))
                    draw.text((15, 178), f"_{parts[1]}.mp4", font=font_medium, fill=(0, 255, 255))
                else:
                    draw.text((15, 155), clean_fname[:15], font=font_medium, fill=(0, 255, 255))
            else:
                draw.text((15, 155), clean_fname[:15], font=font_medium, fill=(0, 255, 255))

        border_color = (0, 255, 0) if not is_event else (255, 255, 0)
        draw.rectangle((2, 2, 238, 238), outline=border_color, width=3)
            
        lcd.display(img)
    except Exception as e:
        print(f"[LCD DRAW ERROR] {e}")

def cleanup_old_files():
    try:
        files = glob.glob(os.path.join(NORMAL_DIR, "*.mp4"))
        if not files:
            return
        files.sort(key=os.path.getmtime)
        while len(files) > MAX_NORMAL_FILES:
            oldest_file = files.pop(0)
            if os.path.exists(oldest_file):
                os.remove(oldest_file)
                print(f"[CLEANUP] 古い動画を削除: {os.path.basename(oldest_file)}")
    except Exception as e:
        print(f"[CLEANUP ERROR] {e}")

def blink_led(times, interval=0.08):
    try:
        for _ in range(times):
            GPIO.output(LED_PIN, GPIO.HIGH)
            time.sleep(interval)
            GPIO.output(LED_PIN, GPIO.LOW)
            time.sleep(interval)
    except:
        pass

def safe_shutdown():
    print("\n[SYSTEM] 🚨 KEY2長押し検知！安全にシャットダウンします...")
    update_lcd_status("", is_shutdown=True)
    global current_process
    if current_process and current_process.poll() is None:
        current_process.terminate()
        current_process.wait()
    
    blink_led(10, 0.05)
    try:
        GPIO.cleanup()
    except:
        pass
    os.system("sudo shutdown -h now")

print("=== 自作ドライブレコーダー (シャットダウン長押し判定強化版) 起動 ===")

draw_raspi_logo()

current_process = None

try:
    while True:
        cleanup_old_files()

        now_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        current_filename = os.path.join(NORMAL_DIR, f"rec_{now_str}.mp4")
        event_flag = False

        cmd = [
            "rpicam-vid",
            "-t", str(REC_TIME * 1000),
            "--width", "1280",
            "--height", "720",
"--vflip", #  jouge hanten
            "-o", current_filename,
            "--nopreview"
        ]
        
        current_process = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        GPIO.output(LED_PIN, GPIO.HIGH)
        print(f"[RECORDING] 録画中: {os.path.basename(current_filename)}")

        start_time = time.time()
        last_lcd_update = 0
        btn_shutdown_press_start = None

        while time.time() - start_time < REC_TIME:
            if current_process.poll() is not None:
                break

            now_time = time.time()

            # 1秒ごとに画面更新
            if now_time - last_lcd_update >= 1.0:
                status_str = "REC [EVENT]" if event_flag else "REC DIRECTORY"
                update_lcd_status(status_str, current_filename, is_event=event_flag)
                last_lcd_update = now_time

            # KEY1: イベント保護
            if GPIO.input(BTN_EVENT_PIN) == GPIO.LOW:
                if not event_flag:
                    event_flag = True
                    print(f"\n[EVENT] 🚨 KEY1検知！動画 [{os.path.basename(current_filename)}] を保護指定！")
                    update_lcd_status("REC [EVENT]", current_filename, is_event=True)
                    blink_led(5, 0.08)
                    GPIO.output(LED_PIN, GPIO.HIGH)

                    subprocess.run(["/usr/local/bin/send_event_ntfy.sh"])

            # KEY2: シャットダウン判定（タイムスタンプ方式で1.5秒確実に判定）
            if GPIO.input(BTN_SHUTDOWN_PIN) == GPIO.LOW:
                if btn_shutdown_press_start is None:
                    btn_shutdown_press_start = time.time()
                elif time.time() - btn_shutdown_press_start >= SHUTDOWN_HOLD_TIME:
                    safe_shutdown()
                    os._exit(0)
            else:
                btn_shutdown_press_start = None

            time.sleep(0.05)

        if current_process and current_process.poll() is None:
            current_process.wait()

        GPIO.output(LED_PIN, GPIO.LOW)

        if event_flag and os.path.exists(current_filename):
            event_filename = os.path.join(EVENT_DIR, f"EVENT_{os.path.basename(current_filename)}")
            os.rename(current_filename, event_filename)
            print(f"[EVENT SAVED] 保護フォルダに移動完了: {os.path.basename(event_filename)}\n")

except KeyboardInterrupt:
    print("\n[SYSTEM] プログラムを停止しました。")
finally:
    if current_process and current_process.poll() is None:
        current_process.terminate()
    try:
        GPIO.output(LED_PIN, GPIO.LOW)
        GPIO.cleanup()
    except:
        pass
