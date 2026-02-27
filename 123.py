import sys
import os
import json
import time
import threading
import tkinter as tk
from tkinter import ttk, messagebox
import pyautogui
import keyboard
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageGrab
import pydirectinput
from dataclasses import dataclass, asdict
from typing import List, Dict, Optional, Tuple
import queue

# Конфигурация
CONFIG_FILE = "screen_watcher_config.json"
GLOBAL_COOLDOWN = 20.0  # минимум секунд между ЛЮБЫМИ нажатиями

@dataclass
class WatchRule:
    """Правило отслеживания"""
    text: str
    key_to_press: str
    enabled: bool = True
    last_trigger_time: float = 0
    cooldown: float = 2.0  # Секунд между срабатываниями


@dataclass
class Config:
    """Конфигурация приложения"""
    watch_area: Tuple[int, int, int, int] = (0, 0, 800, 600)  # x, y, width, height
    rules: List[WatchRule] = None
    check_interval: float = 0.5  # Интервал проверки (секунды)

    def __post_init__(self):
        if self.rules is None:
            self.rules = []


class ScreenWatcherGUI:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Screen Watcher for CS2 MVP")
        self.root.geometry("600x700")

        # Загрузка конфигурации
        self.config = self.load_config()

        # Переменные для состояния
        self.is_watching = False
        self.watch_thread = None
        self.stop_event = threading.Event()
        self.selection_mode = False
        self.selection_rect = None
        self.selection_start = None
        self.selection_window = None
        self.selection_canvas = None

        # Очередь для безопасного обновления GUI из потока
        self.update_queue = queue.Queue()

        # Настройка горячих клавиш
        self.setup_hotkeys()

        # Создание GUI
        self.create_widgets()

        # Начальная установка цвета
        self.update_gui_color()

        # Запуск проверки очереди обновлений
        self.process_queue()

        # Обработка закрытия окна
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)
        self.last_global_trigger_time = 0.0

    def can_trigger(self) -> bool:
        """Проверка глобального cooldown"""
        return (time.time() - self.last_global_trigger_time) >= GLOBAL_COOLDOWN

    def setup_hotkeys(self):
        """Настройка глобальных горячих клавиш"""
        try:
            keyboard.add_hotkey('ctrl+shift+s', self.toggle_watching)
        except Exception as e:
            print(f"Не удалось установить горячую клавишу: {e}")

    def create_widgets(self):
        """Создание элементов интерфейса"""
        # Основной фрейм
        main_frame = ttk.Frame(self.root, padding="10")
        main_frame.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))

        # Заголовок
        title_label = ttk.Label(main_frame, text="Screen Watcher for CS2 MVP",
                                font=("Arial", 16, "bold"))
        title_label.grid(row=0, column=0, columnspan=3, pady=(0, 20))

        # Секция области поиска
        area_frame = ttk.LabelFrame(main_frame, text="Область поиска", padding="10")
        area_frame.grid(row=1, column=0, columnspan=3, sticky=(tk.W, tk.E), pady=(0, 10))

        # Координаты области
        ttk.Label(area_frame, text="X:").grid(row=0, column=0, sticky=tk.W)
        self.x_var = tk.StringVar(value=str(self.config.watch_area[0]))
        ttk.Entry(area_frame, textvariable=self.x_var, width=6).grid(row=0, column=1)

        ttk.Label(area_frame, text="Y:").grid(row=0, column=2, sticky=tk.W)
        self.y_var = tk.StringVar(value=str(self.config.watch_area[1]))
        ttk.Entry(area_frame, textvariable=self.y_var, width=6).grid(row=0, column=3)

        ttk.Label(area_frame, text="Ширина:").grid(row=0, column=4, sticky=tk.W)
        self.w_var = tk.StringVar(value=str(self.config.watch_area[2]))
        ttk.Entry(area_frame, textvariable=self.w_var, width=6).grid(row=0, column=5)

        ttk.Label(area_frame, text="Высота:").grid(row=0, column=6, sticky=tk.W)
        self.h_var = tk.StringVar(value=str(self.config.watch_area[3]))
        ttk.Entry(area_frame, textvariable=self.h_var, width=6).grid(row=0, column=7)

        # Кнопка для выбора области
        ttk.Button(area_frame, text="Выбрать область",
                   command=self.start_area_selection).grid(row=0, column=8, padx=(10, 0))

        # Секция правил
        rules_frame = ttk.LabelFrame(main_frame, text="Правила отслеживания", padding="10")
        rules_frame.grid(row=2, column=0, columnspan=3, sticky=(tk.W, tk.E), pady=(0, 10))

        # Заголовки
        ttk.Label(rules_frame, text="Текст для поиска", font=("Arial", 10, "bold")).grid(row=0, column=0, padx=5)
        ttk.Label(rules_frame, text="Кнопка для нажатия", font=("Arial", 10, "bold")).grid(row=0, column=1, padx=5)
        ttk.Label(rules_frame, text="Вкл", font=("Arial", 10, "bold")).grid(row=0, column=2, padx=5)
        ttk.Label(rules_frame, text="Действия", font=("Arial", 10, "bold")).grid(row=0, column=3, padx=5)

        # Список правил
        self.rule_widgets = []
        self.rules_frame = rules_frame
        self.refresh_rules_list()

        # Кнопка добавления правила
        ttk.Button(rules_frame, text="+ Добавить правило",
                   command=self.add_rule).grid(row=100, column=0, columnspan=4, pady=(10, 0))

        # Настройки проверки
        settings_frame = ttk.LabelFrame(main_frame, text="Настройки", padding="10")
        settings_frame.grid(row=3, column=0, columnspan=3, sticky=(tk.W, tk.E), pady=(0, 10))

        ttk.Label(settings_frame, text="Интервал проверки (сек):").grid(row=0, column=0, sticky=tk.W)
        self.interval_var = tk.StringVar(value=str(self.config.check_interval))
        ttk.Entry(settings_frame, textvariable=self.interval_var, width=10).grid(row=0, column=1)

        # Кнопки управления
        control_frame = ttk.Frame(main_frame)
        control_frame.grid(row=4, column=0, columnspan=3, pady=(10, 0))

        self.start_button = ttk.Button(control_frame, text="▶ Запустить",
                                       command=self.toggle_watching, width=15)
        self.start_button.grid(row=0, column=0, padx=5)

        ttk.Button(control_frame, text="💾 Сохранить",
                   command=self.save_config, width=10).grid(row=0, column=1, padx=5)

        ttk.Button(control_frame, text="↺ Сбросить",
                   command=self.reset_config, width=10).grid(row=0, column=2, padx=5)

        # Статус
        self.status_label = ttk.Label(main_frame, text="Статус: Остановлен",
                                      font=("Arial", 10))
        self.status_label.grid(row=5, column=0, columnspan=3, pady=(10, 0))

        # Горячие клавиши
        hotkey_label = ttk.Label(main_frame,
                                 text="Горячая клавиша: Ctrl+Shift+S для запуска/остановки",
                                 font=("Arial", 8))
        hotkey_label.grid(row=6, column=0, columnspan=3, pady=(5, 0))

    def refresh_rules_list(self):
        """Обновление списка правил"""
        # Очистка старых виджетов
        for widgets in self.rule_widgets:
            for widget in widgets.values():
                if widget:  # Проверяем, что виджет существует
                    try:
                        widget.destroy()
                    except:
                        pass
        self.rule_widgets = []

        # Создание виджетов для каждого правила
        for i, rule in enumerate(self.config.rules):
            row = i + 1
            widgets = {}

            # Текст
            text_var = tk.StringVar(value=rule.text)
            text_entry = ttk.Entry(self.rules_frame, textvariable=text_var, width=20)
            text_entry.grid(row=row, column=0, padx=5, pady=2)
            widgets['text'] = text_entry
            widgets['text_var'] = text_var

            # Кнопка
            key_var = tk.StringVar(value=rule.key_to_press)
            key_entry = ttk.Entry(self.rules_frame, textvariable=key_var, width=10)
            key_entry.grid(row=row, column=1, padx=5, pady=2)
            widgets['key'] = key_entry
            widgets['key_var'] = key_var

            # Включено
            enabled_var = tk.BooleanVar(value=rule.enabled)
            enabled_cb = ttk.Checkbutton(self.rules_frame, variable=enabled_var)
            enabled_cb.grid(row=row, column=2, padx=5, pady=2)
            widgets['enabled'] = enabled_cb
            widgets['enabled_var'] = enabled_var

            # Кнопка удаления
            delete_btn = ttk.Button(self.rules_frame, text="✖", width=2,
                                    command=lambda idx=i: self.delete_rule(idx))
            delete_btn.grid(row=row, column=3, padx=5, pady=2)
            widgets['delete'] = delete_btn

            # Сохраняем ссылки на переменные для обновления
            widgets['index'] = i
            self.rule_widgets.append(widgets)

    def add_rule(self):
        """Добавление нового правила"""
        new_rule = WatchRule(text="никнейм", key_to_press="f1")
        self.config.rules.append(new_rule)
        self.refresh_rules_list()
        self.save_config()

    def delete_rule(self, index):
        """Удаление правила"""
        if 0 <= index < len(self.config.rules):
            del self.config.rules[index]
            self.refresh_rules_list()
            self.save_config()

    def update_rules_from_gui(self):
        """Обновление правил из GUI"""
        for widget_data in self.rule_widgets:
            idx = widget_data['index']
            if idx < len(self.config.rules):
                try:
                    self.config.rules[idx].text = widget_data['text_var'].get()
                    self.config.rules[idx].key_to_press = widget_data['key_var'].get()
                    self.config.rules[idx].enabled = widget_data['enabled_var'].get()
                except:
                    pass

    def start_area_selection(self):
        """Начало выбора области на экране"""
        if self.is_watching:
            messagebox.showwarning("Внимание", "Остановите отслеживание перед выбором области")
            return

        self.selection_mode = True

        # Создаем окно на весь экран
        self.selection_window = tk.Toplevel(self.root)
        self.selection_window.attributes('-fullscreen', True)
        self.selection_window.attributes('-alpha', 0.3)
        self.selection_window.configure(bg='black')

        # Холст для рисования
        self.selection_canvas = tk.Canvas(self.selection_window, highlightthickness=0)
        self.selection_canvas.pack(fill=tk.BOTH, expand=True)

        # Привязываем события мыши
        self.selection_canvas.bind("<ButtonPress-1>", self.on_mouse_down)
        self.selection_canvas.bind("<B1-Motion>", self.on_mouse_move)
        self.selection_canvas.bind("<ButtonRelease-1>", self.on_mouse_up)

        # Инструкция
        self.selection_canvas.create_text(100, 50, text="Выделите область для поиска и отпустите мышь",
                                          fill="white", font=("Arial", 16))

    def on_mouse_down(self, event):
        """Обработка нажатия мыши"""
        self.selection_start = (event.x, event.y)

    def on_mouse_move(self, event):
        """Обработка движения мыши"""
        if self.selection_start:
            # Удаляем предыдущий прямоугольник
            self.selection_canvas.delete("selection")
            # Рисуем новый
            x1, y1 = self.selection_start
            x2, y2 = event.x, event.y
            self.selection_rect = self.selection_canvas.create_rectangle(
                x1, y1, x2, y2, outline='red', width=3, tags="selection"
            )

    def on_mouse_up(self, event):
        """Обработка отпускания мыши"""
        if self.selection_start:
            x1, y1 = self.selection_start
            x2, y2 = event.x, event.y

            # Нормализация координат
            x = min(x1, x2)
            y = min(y1, y2)
            w = abs(x2 - x1)
            h = abs(y2 - y1)

            # Обновляем поля ввода
            self.x_var.set(str(x))
            self.y_var.set(str(y))
            self.w_var.set(str(w))
            self.h_var.set(str(h))

            # Обновляем конфигурацию
            self.config.watch_area = (x, y, w, h)

            # Закрываем окно выбора
            self.selection_window.destroy()
            self.selection_mode = False

    def toggle_watching(self):
        """Запуск/остановка отслеживания"""
        if not self.is_watching:
            # Запуск
            self.update_rules_from_gui()

            # Проверка наличия правил
            enabled_rules = [r for r in self.config.rules if r.enabled]
            if not enabled_rules:
                messagebox.showwarning("Внимание", "Нет активных правил для отслеживания")
                return

            # Обновление области из полей ввода
            try:
                x = int(self.x_var.get())
                y = int(self.y_var.get())
                w = int(self.w_var.get())
                h = int(self.h_var.get())
                self.config.watch_area = (x, y, w, h)
                self.config.check_interval = float(self.interval_var.get())
            except ValueError:
                messagebox.showerror("Ошибка", "Проверьте правильность введенных чисел")
                return

            self.is_watching = True
            self.stop_event.clear()
            self.watch_thread = threading.Thread(target=self.watch_loop, daemon=True)
            self.watch_thread.start()

            self.start_button.config(text="⏸ Остановить")
            self.status_label.config(text="Статус: РАБОТАЕТ (ищем никнеймы)")
        else:
            # Остановка
            self.is_watching = False
            self.stop_event.set()

            self.start_button.config(text="▶ Запустить")
            self.status_label.config(text="Статус: Остановлен")

        self.update_gui_color()

    def watch_loop(self):
        """Основной цикл отслеживания"""
        while not self.stop_event.is_set():
            try:
                # Получаем область экрана
                x, y, w, h = self.config.watch_area

                # Делаем скриншот области
                screenshot = pyautogui.screenshot(region=(x, y, w, h))

                # Преобразуем в текст (упрощенная версия - ищем текст по пикселям)
                # В реальном приложении здесь нужно использовать OCR
                screen_text = self.image_to_text_simple(screenshot)

                current_time = time.time()

                for rule in self.config.rules:
                    if not rule.enabled:
                        continue

                    if rule.text.lower() not in screen_text.lower():
                        continue

                    # Проверяем глобальный cooldown
                    if not self.can_trigger():
                        continue

                    # Проверяем cooldown конкретного правила
                    if current_time - rule.last_trigger_time < rule.cooldown:
                        continue

                    # Триггер
                    self.simulate_key_press(rule.key_to_press)

                    rule.last_trigger_time = current_time
                    self.last_global_trigger_time = current_time

                    self.update_queue.put((
                        'update_status',
                        f"✅ Найден '{rule.text}', нажата '{rule.key_to_press}'"
                    ))

            except Exception as e:
                self.update_queue.put(('update_status', f"❌ Ошибка: {str(e)}"))

            # Пауза между проверками
            time.sleep(self.config.check_interval)

    def image_to_text_simple(self, image):
        """
        Преобразование изображения в текст с помощью Tesseract OCR
        """
        try:
            import pytesseract
            # Укажите здесь ваш путь к tesseract.exe
            pytesseract.pytesseract.tesseract_cmd = r'C:\Program Files\Tesseract-OCR\tesseract.exe'

            # Если нужно, можно указать язык (русский и английский)
            text = pytesseract.image_to_string(image, lang='rus+eng')
            return text
        except Exception as e:
            print(f"Ошибка OCR: {e}")
            return ""

    def simulate_key_press(self, key):
        """Симуляция нажатия клавиши или комбинации"""
        try:
            if '+' in key:
                keys = [k.strip() for k in key.split('+')]

                # Нажимаем все клавиши одновременно
                for k in keys:
                    pydirectinput.keyDown(k)
                    keyboard.press(k)

                # Небольшая пауза для регистрации комбинации
                time.sleep(0.05)

                # Отпускаем все клавиши
                for k in reversed(keys):  # в обратном порядке для корректного отпускания
                    pydirectinput.keyUp(k)
                    keyboard.release(k)
            else:
                pydirectinput.press(key)
                keyboard.send(key)
        except Exception as e:
            print(f"Ошибка при нажатии {key}: {e}")

    def process_queue(self):
        """Обработка очереди обновлений GUI"""
        try:
            while True:
                msg = self.update_queue.get_nowait()
                if msg[0] == 'update_status':
                    self.status_label.config(text=f"Статус: {msg[1]}")
        except queue.Empty:
            pass

        # Обновляем цвет GUI
        self.update_gui_color()

        # Планируем следующую проверку
        self.root.after(100, self.process_queue)

    def update_gui_color(self):
        """Обновление цвета GUI в зависимости от состояния"""
        if self.is_watching:
            self.root.configure(bg='light green')
        else:
            self.root.configure(bg='light gray')

    def save_config(self):
        """Сохранение конфигурации"""
        self.update_rules_from_gui()

        # Обновляем область из полей ввода
        try:
            self.config.watch_area = (
                int(self.x_var.get()),
                int(self.y_var.get()),
                int(self.w_var.get()),
                int(self.h_var.get())
            )
            self.config.check_interval = float(self.interval_var.get())
        except ValueError:
            messagebox.showerror("Ошибка", "Проверьте правильность введенных чисел")
            return

        # Сохраняем в файл
        config_dict = {
            'watch_area': self.config.watch_area,
            'rules': [asdict(r) for r in self.config.rules],
            'check_interval': self.config.check_interval
        }

        try:
            with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
                json.dump(config_dict, f, ensure_ascii=False, indent=2)
            messagebox.showinfo("Успех", "Настройки сохранены")
        except Exception as e:
            messagebox.showerror("Ошибка", f"Не удалось сохранить: {e}")

    def load_config(self):
        """Загрузка конфигурации"""
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                    config_dict = json.load(f)

                # Загружаем правила
                rules = []
                for rule_dict in config_dict.get('rules', []):
                    rule = WatchRule(
                        text=rule_dict.get('text', ''),
                        key_to_press=rule_dict.get('key_to_press', ''),
                        enabled=rule_dict.get('enabled', True),
                        cooldown=rule_dict.get('cooldown', 2.0)
                    )
                    rules.append(rule)

                return Config(
                    watch_area=tuple(config_dict.get('watch_area', (0, 0, 800, 600))),
                    rules=rules,
                    check_interval=config_dict.get('check_interval', 0.5)
                )
            except Exception as e:
                print(f"Ошибка загрузки: {e}")
                return Config()
        else:
            # Создаем конфигурацию по умолчанию с примером правила
            default_rules = [
                WatchRule(text="Player1", key_to_press="f1"),
                WatchRule(text="Player2", key_to_press="f2")
            ]
            return Config(rules=default_rules)

    def reset_config(self):
        """Сброс конфигурации к значениям по умолчанию"""
        self.config = Config(rules=[
            WatchRule(text="Player1", key_to_press="f1"),
            WatchRule(text="Player2", key_to_press="f2")
        ])

        # Обновляем поля ввода
        self.x_var.set(str(self.config.watch_area[0]))
        self.y_var.set(str(self.config.watch_area[1]))
        self.w_var.set(str(self.config.watch_area[2]))
        self.h_var.set(str(self.config.watch_area[3]))
        self.interval_var.set(str(self.config.check_interval))

        # Обновляем список правил
        self.refresh_rules_list()

        messagebox.showinfo("Успех", "Настройки сброшены к значениям по умолчанию")

    def on_closing(self):
        """Обработка закрытия окна"""
        if self.is_watching:
            self.toggle_watching()
        self.save_config()
        self.root.destroy()

    def run(self):
        """Запуск приложения"""
        self.root.mainloop()


def main():
    """Главная функция"""
    # Проверка необходимых библиотек
    required_packages = ['pyautogui', 'keyboard', 'opencv-python', 'pillow', 'pydirectinput']

    print("Screen Watcher for CS2 MVP")
    print("=" * 40)
    print("Для работы программы необходимы:")
    print("1. Установленные библиотеки:")
    for pkg in required_packages:
        print(f"   - {pkg}")
    print("\n2. Для распознавания текста рекомендуется установить pytesseract")
    print("   и tesseract-ocr (отдельно)")
    print("=" * 40)

    # Запуск GUI
    app = ScreenWatcherGUI()
    app.run()


if __name__ == "__main__":
    main()