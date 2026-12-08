# -*- coding: utf-8 -*-
"""
Элмар: Осада — мини-RTS в выдуманном средневековье.
Для Pydroid 3: установите pygame (меню Pip -> pygame) и запустите файл.

Мир: океан и три континента (ваш — юго-запад, вражеский — северо-восток,
нейтральный богатый — юго-восток). Сухопутные юниты НЕ умеют плавать:
через море их возит транспорт.

Управление (пальцем):
  - тянуть по карте — двигать камеру; тап/перетаскивание по миникарте — прыжок
  - тап по своему юниту — выбрать; кнопки "Армия", "Флот", "Рабочие", "Замок"
  - тап по земле — идти, по врагу — атаковать, по руднику/дереву — добывать
  - посадка: выберите юнитов и тапните по СВОЕМУ транспорту, стоящему у берега
  - высадка: выберите транспорт и тапните по берегу (он подплывёт и высадит
    всех) или нажмите "Высадить", когда он уже у берега
  - "Строить": казармы, башня магов, лесопилка, хранилище, верфь, форт
  - тап по своему зданию — его меню найма (верфь строит корабли,
    башня магов — магов и целителей)
"""
import gc
import math
import random
import time
import pygame
from collections import deque, OrderedDict

pygame.init()
screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
SW, SH = screen.get_size()
clock = pygame.time.Clock()

WORLD = 6000                            # размер мира
CELL = 25                               # клетка карты высот
GN = WORLD // CELL                      # клеток по стороне
PC = 50                                 # клетка поиска пути
PG = WORLD // PC
MS = 0.5                                # пикселей картинки ландшафта на ед. мира
MAPPX = int(WORLD * MS)
SEA = 0.12                              # уровень моря
CONT = [(1500, 4200, 1150, 1000),       # наш континент
        (4500, 1700, 1150, 1000),       # вражеский
        (4600, 4600, 1100, 1000)]       # нейтральный

U = max(1.0, min(SW, SH) / 400.0)       # масштаб интерфейса
Z = U * 0.85                            # масштаб мира
BTN_H = int(50 * U)                     # высота кнопки панели
MAX_ARMY = 60
NF = 6                                  # кадров ходьбы
NB = 200                                # размер корзины пространственной сетки
TG = 128                                # размер корзины сетки юнитов
ENEMY_CAP = 40                          # лимит армии врага (иначе копится и тормозит)
FIELD_BUDGET = 0.004                    # сек. на кадр для расчёта карт пути
WAIT = ()                               # метка: карта пути ещё считается
DIRS8 = [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)]


def load_font(size):
    for path in ("/system/fonts/Roboto-Regular.ttf",
                 "/system/fonts/DroidSans.ttf",
                 "/system/fonts/NotoSans-Regular.ttf"):
        try:
            return pygame.font.Font(path, size)
        except Exception:
            pass
    return pygame.font.Font(None, size)   # запасной вариант (без кириллицы)


F_HUD = load_font(int(15 * U))
F_BTN = load_font(int(11.5 * U))
F_SUB = load_font(int(9.5 * U))
F_TAG = load_font(max(10, int(10 * U)))
F_BIG = load_font(int(30 * U))

_tc = {}


def txt(s, font, color):
    k = (s, id(font), color)
    img = _tc.get(k)
    if img is None:
        img = font.render(s, True, color)
        if len(_tc) > 500:
            _tc.clear()
        _tc[k] = img
    return img


def text(s, font, color, center=None, left=None):
    img = txt(s, font, color)
    r = img.get_rect()
    if center:
        r.center = center
    elif left:
        r.midleft = left
    screen.blit(img, r)


def lerp(a, b, t):
    t = max(0.0, min(1.0, t))
    return (int(a[0] + (b[0] - a[0]) * t),
            int(a[1] + (b[1] - a[1]) * t),
            int(a[2] + (b[2] - a[2]) * t))


def ramp(a, stops):
    if a <= stops[0][0]:
        return stops[0][1]
    for k in range(1, len(stops)):
        if a <= stops[k][0]:
            a0, c0 = stops[k - 1]
            a1, c1 = stops[k]
            return lerp(c0, c1, (a - a0) / (a1 - a0))
    return stops[-1][1]


def cl(c, k=1.0, add=0.0):
    return (max(0, min(255, int(c[0] * k + add))),
            max(0, min(255, int(c[1] * k + add))),
            max(0, min(255, int(c[2] * k + add))))


def team_color(team, light=False):
    if team == "p":
        return (150, 180, 240) if light else (60, 110, 220)
    return (235, 150, 150) if light else (200, 50, 50)


LAND_STOPS = [(0.0, (226, 212, 152)), (0.05, (208, 196, 138)),
              (0.11, (124, 168, 82)), (0.30, (92, 148, 68)),
              (0.42, (62, 115, 52)), (0.50, (96, 100, 78)),
              (0.58, (124, 118, 106)), (0.78, (152, 148, 144)),
              (0.95, (238, 240, 246))]
SHALLOW, MIDSEA, DEEPSEA = (92, 196, 208), (44, 126, 176), (14, 48, 108)


class Noise:
    """Простой гладкий шум значений (без numpy)."""
    def __init__(self, rnd, n):
        self.n = n
        self.g = [[rnd.random() for _ in range(n + 2)] for _ in range(n + 2)]

    def at(self, u, v):
        x, y = u * self.n, v * self.n
        i, j = int(x), int(y)
        fx, fy = x - i, y - j
        fx = fx * fx * (3 - 2 * fx)
        fy = fy * fy * (3 - 2 * fy)
        g = self.g
        a = g[j][i] + (g[j][i + 1] - g[j][i]) * fx
        b = g[j + 1][i] + (g[j + 1][i + 1] - g[j + 1][i]) * fx
        return a + (b - a) * fy


# ---------- характеристики ----------
KINDS = {
    "peasant": dict(title="Крестьянин", hp=40, speed=90, dmg=3, rng=24, cd=1.0, r=11, gold=50, wood=0, bt=6),
    "footman": dict(title="Пехотинец", hp=110, speed=80, dmg=12, rng=26, cd=0.8, r=13, gold=70, wood=0, bt=6),
    "archer": dict(title="Лучник", hp=60, speed=85, dmg=9, rng=150, cd=1.0, r=12, gold=60, wood=40, bt=6),
    "mage": dict(title="Боевой маг", hp=55, speed=80, dmg=20, rng=135, cd=1.6, r=12, gold=100, wood=60, bt=8),
    "healer": dict(title="Целитель", hp=50, speed=85, dmg=0, rng=0, cd=1.0, r=12, gold=70, wood=30, bt=7),
    "transport": dict(title="Транспорт", hp=220, speed=70, dmg=0, rng=0, cd=1.0, r=24, gold=120, wood=120, bt=12, cap=8),
    "warship": dict(title="Военный корабль", hp=300, speed=85, dmg=16, rng=210, cd=1.6, r=26, gold=150, wood=100, bt=12),
}
SHIPS = ("transport", "warship")
FIGHTERS = ("footman", "archer", "mage", "warship")
LAND_ARMY = ("footman", "archer", "mage", "healer")

BT = {
    "castle": dict(title="Замок", r=60, hp=1500),
    "fort": dict(title="Форт", r=60, hp=900, gold=300, wood=200, zone=0),
    "barracks": dict(title="Казармы", r=42, hp=700, gold=100, wood=100, zone=420),
    "mage": dict(title="Башня магов", r=40, hp=600, gold=200, wood=150, zone=420),
    "sawmill": dict(title="Лесопилка", r=34, hp=450, gold=50, wood=100, zone=800),
    "storage": dict(title="Хранилище", r=34, hp=500, gold=100, wood=80, zone=800),
    "yard": dict(title="Верфь", r=46, hp=700, gold=200, wood=150, zone=1250),
}
BUILD_LIST = ["barracks", "mage", "sawmill", "storage", "yard", "fort"]
BPROD = {"castle": ["peasant"], "fort": ["peasant"], "barracks": ["footman", "archer"],
         "mage": ["mage", "healer"], "yard": ["transport", "warship"]}
ACCEPTS = {"castle": ("gold", "wood"), "fort": ("gold", "wood"),
           "storage": ("gold",), "sawmill": ("wood",)}


class Entity:
    def __init__(self, x, y, team, hp, r):
        self.x, self.y, self.team = x, y, team
        self.hp, self.max, self.r = hp, hp, r

    @property
    def alive(self):
        return self.hp > 0

    def dist(self, o):
        return math.hypot(o.x - self.x, o.y - self.y)


class Node(Entity):
    def __init__(self, x, y, res, amount):
        super().__init__(x, y, None, 1, 34 if res == "gold" else 16)
        self.res, self.amount = res, amount
        self.v = int(x * 7 + y * 13) % 3


class Building(Entity):
    def __init__(self, x, y, team, kind):
        info = BT[kind]
        super().__init__(x, y, team, info["hp"], info["r"])
        self.kind = kind
        self.castle = kind in ("castle", "fort")
        self.queue = []
        self.timer = 0.0
        self.comp = None


class Troop(Entity):
    def __init__(self, x, y, team, kind):
        k = KINDS[kind]
        super().__init__(x, y, team, k["hp"], k["r"])
        self.kind, self.k = kind, k
        self.ship = kind in SHIPS
        self.st = "idle"
        self.tx, self.ty = x, y
        self.target = None
        self.cd = 0.0
        self.carry = 0
        self.ctype = "gold"
        self.gather = 0.0
        self.amove = False
        self.face = 1
        self.anim = random.uniform(0, 6.28)
        self.moving = False
        self.cargo = []
        self.drop = None
        self.gone = False
        self.scan = random.random() * 0.3
        self.pcd = 0.0
        self.direct = True
        self.stuck = 0.0
        self.nopath = False
        self.cgoal = None
        self.cg = 0.0
        self.heal_cd = 0.0
        self.seek = None
        self.gkey = None
        self.gcell = None
        self.ckey = None
        self.ccell = None
        self.uid = 0


# ======================================================================
#                       СПРАЙТЫ (рисуются один раз)
# ======================================================================
SPR = {}
SKIN = (238, 202, 160)


def troop_sprite(kind, team, face, frame, carry, pose):
    key = ("t", kind, team, face, frame, carry, pose)
    v = SPR.get(key)
    if v:
        return v
    r = KINDS[kind]["r"]
    u = r * Z / 12.0
    W, H = int(46 * u), int(46 * u)
    ax, ay = W // 2, int(30 * u)
    s = pygame.Surface((W, H), pygame.SRCALPHA)
    col, lig = team_color(team), team_color(team, True)
    f = face
    sw = math.sin(2 * math.pi * frame / NF) if frame >= 0 else 0.0
    yb = ay - abs(sw) * 1.8 * u
    x = ax
    lw = max(1, int(1.4 * u))
    pygame.draw.ellipse(s, (0, 0, 0, 75), (ax - 12 * u, ay + 5 * u, 24 * u, 9 * u))
    pygame.draw.ellipse(s, col, (ax - 12 * u, ay + 5 * u, 24 * u, 9 * u), lw)

    if kind == "peasant":
        for sg in (-1, 1):
            pygame.draw.line(s, (96, 70, 44), (x + sg * 2.5 * u, yb + 5 * u),
                             (x + sg * 2.5 * u + sg * sw * 2 * u, yb + 10 * u), max(2, int(2.2 * u)))
        pygame.draw.ellipse(s, lig, (x - 5 * u, yb - 6 * u, 10 * u, 13 * u))
        pygame.draw.line(s, (110, 80, 50), (x - 5 * u, yb + 2 * u), (x + 5 * u, yb + 2 * u), lw)
        if carry:
            sack = (236, 192, 48) if carry == 1 else (110, 74, 40)
            pygame.draw.circle(s, sack, (int(x - f * 6 * u), int(yb)), max(2, int(3.6 * u)))
        pygame.draw.circle(s, SKIN, (int(x), int(yb - 9 * u)), max(2, int(4 * u)))
        pygame.draw.ellipse(s, (216, 188, 96), (x - 7.5 * u, yb - 13 * u, 15 * u, 4 * u))
        pygame.draw.ellipse(s, (226, 200, 110), (x - 4 * u, yb - 17 * u, 8 * u, 6 * u))
        hx = x + f * 7 * u
        pygame.draw.line(s, (110, 76, 40), (hx, yb + 7 * u), (hx, yb - 12 * u), max(1, int(1.6 * u)))
        for k in (-2, 0, 2):
            pygame.draw.line(s, (190, 190, 196), (hx + k * u, yb - 12 * u), (hx + k * u, yb - 17 * u), 1)
        pygame.draw.line(s, (190, 190, 196), (hx - 2 * u, yb - 12 * u), (hx + 2 * u, yb - 12 * u), 1)
    elif kind == "footman":
        steel = (164, 170, 182)
        for sg in (-1, 1):
            pygame.draw.line(s, (88, 90, 100), (x + sg * 3 * u, yb + 5 * u),
                             (x + sg * 3 * u + sg * sw * 2 * u, yb + 11 * u), max(2, int(2.6 * u)))
        pygame.draw.ellipse(s, steel, (x - 6.5 * u, yb - 7 * u, 13 * u, 14 * u))
        pygame.draw.rect(s, col, (x - 2.2 * u, yb - 6 * u, 4.4 * u, 12 * u))
        pygame.draw.ellipse(s, (110, 114, 124), (x - 6.5 * u, yb - 7 * u, 13 * u, 14 * u), lw)
        hx, hy = x + f * 6.5 * u, yb
        ex, ey = (hx + f * 14 * u, hy - 3 * u) if pose else (hx + f * 4 * u, hy - 16 * u)
        pygame.draw.line(s, (214, 216, 224), (hx, hy), (ex, ey), max(2, int(2 * u)))
        pygame.draw.line(s, (120, 84, 44), (hx - 2 * u, hy - 1 * u), (hx + 2 * u, hy - 1 * u), max(1, int(1.6 * u)))
        sx = x - f * 8 * u
        pygame.draw.ellipse(s, col, (sx - 4.5 * u, yb - 6 * u, 9 * u, 13 * u))
        pygame.draw.ellipse(s, (235, 235, 240), (sx - 4.5 * u, yb - 6 * u, 9 * u, 13 * u), lw)
        pygame.draw.circle(s, steel, (int(x), int(yb - 10 * u)), max(3, int(5 * u)))
        pygame.draw.line(s, (60, 62, 70), (x - 3.5 * u, yb - 9.5 * u), (x + 3.5 * u, yb - 9.5 * u), max(1, int(1.6 * u)))
        pygame.draw.ellipse(s, col, (x - 1.8 * u, yb - 18 * u, 3.6 * u, 6 * u))
    elif kind == "archer":
        green = cl(col, 0.55, 8)
        for sg in (-1, 1):
            pygame.draw.line(s, (92, 68, 42), (x + sg * 2.5 * u, yb + 5 * u),
                             (x + sg * 2.5 * u + sg * sw * 2 * u, yb + 10 * u), max(2, int(2.2 * u)))
        pygame.draw.ellipse(s, col, (x - 5.5 * u, yb - 6 * u, 11 * u, 13 * u))
        pygame.draw.rect(s, (110, 76, 40), (x - f * 8 * u - 1.5 * u, yb - 9 * u, 3 * u, 9 * u))
        pygame.draw.line(s, (230, 230, 230), (x - f * 8 * u, yb - 9 * u), (x - f * 8 * u, yb - 12 * u), max(1, int(1.2 * u)))
        pygame.draw.circle(s, SKIN, (int(x), int(yb - 9 * u)), max(2, int(4 * u)))
        pygame.draw.polygon(s, green, [(x - 5 * u, yb - 8 * u), (x + 5 * u, yb - 8 * u), (x, yb - 18 * u)])
        pygame.draw.circle(s, SKIN, (int(x + f * 1.5 * u), int(yb - 8 * u)), max(1, int(2.4 * u)))
        rx = x + 4 * u if f > 0 else x - 14 * u
        rect = pygame.Rect(int(rx), int(yb - 10 * u), int(10 * u), int(20 * u))
        a0, a1 = (-math.pi / 2, math.pi / 2) if f > 0 else (math.pi / 2, 3 * math.pi / 2)
        pygame.draw.arc(s, (130, 88, 44), rect, a0, a1, max(2, int(1.8 * u)))
        pygame.draw.line(s, (235, 235, 235), (rect.x + rect.w // 2, rect.y), (rect.x + rect.w // 2, rect.bottom), 1)
    elif kind == "mage":
        robe = lerp(col, (110, 60, 170), 0.55)
        dark = cl(robe, 0.7)
        body = [(x - 7 * u, yb + 10 * u), (x + 7 * u, yb + 10 * u), (x + 4.5 * u, yb - 6 * u), (x - 4.5 * u, yb - 6 * u)]
        pygame.draw.polygon(s, robe, body)
        pygame.draw.polygon(s, dark, body, lw)
        pygame.draw.line(s, (230, 200, 90), (x - 4.8 * u, yb + 1 * u), (x + 4.8 * u, yb + 1 * u), max(1, int(1.6 * u)))
        pygame.draw.polygon(s, (235, 235, 240), [(x - 3 * u, yb - 8 * u), (x + 3 * u, yb - 8 * u), (x, yb - 2 * u)])
        pygame.draw.circle(s, SKIN, (int(x), int(yb - 10 * u)), max(2, int(3.6 * u)))
        pygame.draw.ellipse(s, dark, (x - 7.5 * u, yb - 14 * u, 15 * u, 4 * u))
        hat = [(x - 5 * u, yb - 12.5 * u), (x + 5 * u, yb - 12.5 * u), (x - f * 2 * u, yb - 25 * u)]
        pygame.draw.polygon(s, robe, hat)
        pygame.draw.polygon(s, dark, hat, lw)
        pygame.draw.line(s, col, (x - 5 * u, yb - 13 * u), (x + 5 * u, yb - 13 * u), max(2, int(2 * u)))
        sx = x + f * 8 * u
        pygame.draw.line(s, (110, 76, 40), (sx, yb + 10 * u), (sx, yb - 14 * u), max(1, int(1.8 * u)))
        orb = (4.2 if pose else 3.0) * u
        pygame.draw.circle(s, (120, 190, 255), (int(sx), int(yb - 17 * u)), max(2, int(orb)))
        pygame.draw.circle(s, (240, 250, 255), (int(sx), int(yb - 17 * u)), max(1, int(orb * 0.5)))
        if pose:
            for ang in range(0, 360, 60):
                a = math.radians(ang)
                pygame.draw.line(s, (200, 150, 255),
                                 (sx + math.cos(a) * 5 * u, yb - 17 * u + math.sin(a) * 5 * u),
                                 (sx + math.cos(a) * 8 * u, yb - 17 * u + math.sin(a) * 8 * u), max(1, int(1.2 * u)))
    elif kind == "healer":
        robe = (240, 236, 222)
        body = [(x - 7 * u, yb + 10 * u), (x + 7 * u, yb + 10 * u), (x + 4.5 * u, yb - 6 * u), (x - 4.5 * u, yb - 6 * u)]
        pygame.draw.polygon(s, robe, body)
        pygame.draw.polygon(s, (170, 165, 150), body, lw)
        pygame.draw.line(s, col, (x - 6.8 * u, yb + 9 * u), (x + 6.8 * u, yb + 9 * u), max(2, int(2 * u)))
        gl = max(2, int(1.8 * u))
        pygame.draw.line(s, (60, 185, 90), (x, yb - 5 * u), (x, yb + 2 * u), gl)
        pygame.draw.line(s, (60, 185, 90), (x - 3.5 * u, yb - 1.5 * u), (x + 3.5 * u, yb - 1.5 * u), gl)
        pygame.draw.circle(s, SKIN, (int(x), int(yb - 10 * u)), max(2, int(3.8 * u)))
        pygame.draw.ellipse(s, robe, (x - 5.5 * u, yb - 16 * u, 11 * u, 9 * u), 0)
        pygame.draw.circle(s, SKIN, (int(x + f * 1 * u), int(yb - 10 * u)), max(2, int(3 * u)))
        pygame.draw.ellipse(s, (240, 210, 80), (x - 4.5 * u, yb - 21 * u, 9 * u, 3 * u), lw)
        sx = x + f * 8 * u
        pygame.draw.line(s, (110, 76, 40), (sx, yb + 10 * u), (sx, yb - 14 * u), max(1, int(1.8 * u)))
        pygame.draw.circle(s, (240, 210, 80), (int(sx), int(yb - 17 * u)), max(2, int(3.4 * u)), lw)
        pygame.draw.circle(s, (80, 210, 110), (int(sx), int(yb - 17 * u)), max(1, int(1.8 * u)))
    v = (s.convert_alpha(), ax, ay)
    SPR[key] = v
    return v


def ship_sprite(kind, team, face, frame):
    key = ("s", kind, team, face, frame)
    v = SPR.get(key)
    if v:
        return v
    k = KINDS[kind]["r"] * Z
    W, H = int(5.2 * k), int(4.4 * k)
    ax, ay = W // 2, int(2.8 * k)
    s = pygame.Surface((W, H), pygame.SRCALPHA)
    col = team_color(team)
    y = ay + [0, 0.05, 0.1, 0.05][frame] * k
    lw = max(1, int(0.07 * k))
    pygame.draw.ellipse(s, (0, 0, 0, 70), (ax - 1.5 * k, y + 0.15 * k, 3.0 * k, 0.55 * k))
    pygame.draw.ellipse(s, (235, 246, 250), (ax - 1.6 * k, y + 0.05 * k, 3.2 * k, 0.6 * k), max(2, lw))
    if kind == "transport":
        hull = [(ax - 1.2 * k, y - 0.25 * k), (ax + 1.0 * k, y - 0.25 * k), (ax + 1.45 * k, y - 0.5 * k),
                (ax + 0.9 * k, y + 0.4 * k), (ax - 0.9 * k, y + 0.4 * k)]
        pygame.draw.polygon(s, (126, 86, 48), hull)
        pygame.draw.polygon(s, (66, 42, 24), hull, max(2, lw))
        pygame.draw.line(s, (176, 124, 72), (ax - 1.1 * k, y - 0.05 * k), (ax + 1.05 * k, y - 0.05 * k), max(2, lw))
        pygame.draw.line(s, col, (ax - 1.0 * k, y + 0.12 * k), (ax + 0.95 * k, y + 0.12 * k), max(2, int(0.1 * k)))
        for cx in (-0.9, -0.5):
            pygame.draw.rect(s, (150, 106, 60), (ax + cx * k, y - 0.55 * k, 0.32 * k, 0.3 * k))
            pygame.draw.rect(s, (80, 54, 30), (ax + cx * k, y - 0.55 * k, 0.32 * k, 0.3 * k), 1)
        pygame.draw.circle(s, (100, 70, 40), (int(ax + 0.7 * k), int(y - 0.4 * k)), max(2, int(0.17 * k)))
        masts = [0.1]
        sail = (238, 232, 216)
    else:
        hull = [(ax - 1.55 * k, y - 0.3 * k), (ax + 1.2 * k, y - 0.3 * k), (ax + 1.8 * k, y - 0.6 * k),
                (ax + 1.15 * k, y + 0.4 * k), (ax - 1.2 * k, y + 0.4 * k)]
        pygame.draw.polygon(s, (92, 62, 38), hull)
        pygame.draw.polygon(s, (50, 32, 20), hull, max(2, lw))
        pygame.draw.line(s, col, (ax - 1.4 * k, y - 0.1 * k), (ax + 1.2 * k, y - 0.1 * k), max(2, int(0.12 * k)))
        for cx in (-0.9, -0.3, 0.3):
            pygame.draw.circle(s, (30, 30, 34), (int(ax + cx * k), int(y + 0.12 * k)), max(2, int(0.11 * k)))
        pygame.draw.line(s, (40, 40, 44), (ax + 1.4 * k, y - 0.45 * k), (ax + 1.75 * k, y - 0.55 * k), max(2, int(0.1 * k)))
        masts = [-0.55, 0.45]
        sail = lerp(col, (255, 255, 255), 0.15)
    for mx in masts:
        xm = ax + mx * k
        pygame.draw.line(s, (80, 56, 34), (xm, y - 0.2 * k), (xm, y - 1.95 * k), max(2, int(0.1 * k)))
        pts = [(xm - 0.5 * k, y - 1.75 * k), (xm + 0.5 * k, y - 1.75 * k), (xm + 0.6 * k, y - 1.15 * k),
               (xm + 0.5 * k, y - 0.55 * k), (xm - 0.5 * k, y - 0.55 * k), (xm - 0.4 * k, y - 1.15 * k)]
        pygame.draw.polygon(s, sail, pts)
        pygame.draw.polygon(s, (110, 100, 90), pts, max(1, int(0.04 * k)))
        pygame.draw.line(s, col, (xm - 0.45 * k, y - 1.2 * k), (xm + 0.55 * k, y - 1.2 * k), max(2, int(0.12 * k)))
    xm = ax + masts[-1] * k
    pygame.draw.polygon(s, col, [(xm, y - 1.95 * k), (xm - 0.5 * k, y - 1.8 * k), (xm, y - 1.65 * k)])
    if face < 0:
        s = pygame.transform.flip(s, True, False)
    v = (s.convert_alpha(), ax, ay)
    SPR[key] = v
    return v


def tree_sprite(v):
    key = ("tree", v)
    r = SPR.get(key)
    if r:
        return r
    W, H = int(34 * Z), int(48 * Z)
    ax, ay = W // 2, int(34 * Z)
    s = pygame.Surface((W, H), pygame.SRCALPHA)
    pygame.draw.ellipse(s, (0, 0, 0, 70), (ax - 13 * Z, ay + 4 * Z, 26 * Z, 8 * Z))
    pygame.draw.rect(s, (90, 60, 32), (ax - 2 * Z, ay + 1 * Z, 4 * Z, 9 * Z))
    greens = [((24, 78, 44), (34, 100, 54), (46, 124, 62)),
              ((30, 84, 40), (44, 108, 50), (62, 134, 62)),
              ((20, 70, 56), (30, 96, 70), (44, 120, 82))][v]
    for (w, top, base), c in zip(((11, -11, 5), (8.5, -20, -4), (6, -29, -13)), greens):
        pygame.draw.polygon(s, c, [(ax - w * Z, ay + (base + 3) * Z), (ax + w * Z, ay + (base + 3) * Z),
                                   (ax, ay + top * Z)])
    r = (s.convert_alpha(), ax, ay)
    SPR[key] = r
    return r


def gold_sprite():
    r = SPR.get("gold")
    if r:
        return r
    R = 34 * Z
    W, H = int(2.6 * R), int(2.4 * R)
    ax, ay = W // 2, int(1.5 * R)
    s = pygame.Surface((W, H), pygame.SRCALPHA)
    pygame.draw.ellipse(s, (0, 0, 0, 75), (ax - 1.2 * R, ay + 0.15 * R, 2.4 * R, 0.7 * R))
    pts = [(ax - R, ay + .35 * R), (ax - .8 * R, ay - .3 * R), (ax - .3 * R, ay - .75 * R),
           (ax + .4 * R, ay - .65 * R), (ax + .95 * R, ay - .05 * R), (ax + .8 * R, ay + .4 * R)]
    pygame.draw.polygon(s, (104, 96, 90), pts)
    pygame.draw.polygon(s, (140, 130, 120), [pts[1], pts[2], pts[3], (ax + .1 * R, ay - .1 * R)])
    pygame.draw.polygon(s, (60, 55, 50), pts, 2)
    for dx, dy, rr in ((-.35, -.15, .2), (.25, -.3, .17), (.45, .05, .22), (-.05, .1, .18), (-.6, .15, .13)):
        c = (int(ax + dx * R), int(ay + dy * R))
        pygame.draw.circle(s, (236, 190, 40), c, max(2, int(rr * R)))
        pygame.draw.circle(s, (255, 238, 140), (c[0] - 1, c[1] - 1), max(1, int(rr * R * 0.4)))
    r = (s.convert_alpha(), ax, ay)
    SPR["gold"] = r
    return r


def building_sprite(kind, team):
    key = ("b", kind, team)
    v = SPR.get(key)
    if v:
        return v
    R = int(BT[kind]["r"] * Z)
    W, H = int(3.6 * R), int(4.0 * R)
    ax, ay = W // 2, int(2.8 * R)
    s = pygame.Surface((W, H), pygame.SRCALPHA)
    r = R
    x, y = ax, ay
    col = team_color(team)
    dark = cl(col, 0.65)
    stone = (166, 163, 154)
    pygame.draw.ellipse(s, (0, 0, 0, 80), (x - r * 1.35, y + r * 0.3, r * 2.7, r * 0.75))

    if kind in ("castle", "fort"):
        wall = pygame.Rect(x - r, y - int(.45 * r), 2 * r, int(1.05 * r))
        pygame.draw.rect(s, stone, wall)
        for k in range(1, 4):
            pygame.draw.line(s, (138, 135, 128), (wall.x, wall.y + k * wall.h // 4), (wall.right, wall.y + k * wall.h // 4), 1)
        for k in range(6):
            cw = 2 * r / 6
            pygame.draw.rect(s, stone, (x - r + k * cw + cw * .12, y - int(.45 * r) - int(.12 * r), cw * .55, int(.12 * r) + 1))
        pygame.draw.rect(s, (70, 68, 64), wall, 2)
        keep = pygame.Rect(x - int(.38 * r), y - int(1.0 * r), int(.76 * r), int(.7 * r))
        pygame.draw.rect(s, (182, 178, 168), keep)
        pygame.draw.rect(s, (70, 68, 64), keep, 2)
        roof = [(x - .48 * r, y - 1.0 * r), (x + .48 * r, y - 1.0 * r), (x, y - 1.45 * r)]
        pygame.draw.polygon(s, col, roof)
        pygame.draw.polygon(s, dark, roof, 2)
        pygame.draw.rect(s, (40, 36, 34), (x - .06 * r, y - .88 * r, .12 * r, .22 * r))
        pygame.draw.line(s, (60, 40, 20), (x, y - 1.45 * r), (x, y - 1.85 * r), 2)
        pygame.draw.polygon(s, col, [(x, y - 1.85 * r), (x + .4 * r, y - 1.75 * r), (x, y - 1.65 * r)])
        for sx in (-1, 1):
            tx, ty = x + sx * r, y - .95 * r
            tw = int(.56 * r)
            pygame.draw.rect(s, (186, 182, 172), (tx - tw // 2, ty, tw, int(1.55 * r)))
            pygame.draw.rect(s, (70, 68, 64), (tx - tw // 2, ty, tw, int(1.55 * r)), 2)
            tr = [(tx - .36 * r, ty), (tx + .36 * r, ty), (tx, ty - .5 * r)]
            pygame.draw.polygon(s, col, tr)
            pygame.draw.polygon(s, dark, tr, 2)
            pygame.draw.rect(s, (40, 36, 34), (tx - .05 * r, ty + .3 * r, .1 * r, .22 * r))
        pygame.draw.rect(s, (58, 40, 28), (x - .2 * r, y + .08 * r, .4 * r, .52 * r))
        pygame.draw.circle(s, (58, 40, 28), (int(x), int(y + .08 * r)), int(.2 * r))
    elif kind == "barracks":
        body = pygame.Rect(x - int(.85 * r), y - int(.2 * r), int(1.7 * r), int(.8 * r))
        pygame.draw.rect(s, (148, 106, 66), body)
        for k in range(1, 8):
            pygame.draw.line(s, (120, 84, 50), (body.x + k * body.w // 8, body.y), (body.x + k * body.w // 8, body.bottom), 1)
        pygame.draw.rect(s, (60, 40, 24), body, 2)
        roof = [(x - r, y - .2 * r), (x + r, y - .2 * r), (x + .55 * r, y - .85 * r), (x - .55 * r, y - .85 * r)]
        pygame.draw.polygon(s, col, roof)
        pygame.draw.polygon(s, dark, roof, 2)
        pygame.draw.line(s, dark, (x - .75 * r, y - .52 * r), (x + .75 * r, y - .52 * r), 2)
        pygame.draw.rect(s, (52, 36, 26), (x - .18 * r, y + .12 * r, .36 * r, .48 * r))
        pygame.draw.line(s, (210, 210, 220), (x - .5 * r, y), (x - .3 * r, y + .25 * r), 2)
        pygame.draw.line(s, (210, 210, 220), (x - .3 * r, y), (x - .5 * r, y + .25 * r), 2)
        pygame.draw.line(s, (60, 40, 20), (x + .7 * r, y - .2 * r), (x + .7 * r, y - 1.1 * r), 2)
        pygame.draw.polygon(s, col, [(x + .7 * r, y - 1.1 * r), (x + 1.05 * r, y - 1.0 * r), (x + .7 * r, y - .88 * r)])
    elif kind == "mage":
        base = [(x - .62 * r, y + .6 * r), (x + .62 * r, y + .6 * r), (x + .45 * r, y + .15 * r), (x - .45 * r, y + .15 * r)]
        pygame.draw.polygon(s, (130, 122, 150), base)
        body = pygame.Rect(x - int(.4 * r), y - int(1.25 * r), int(.8 * r), int(1.45 * r))
        pygame.draw.rect(s, (176, 166, 198), body)
        for k in range(1, 5):
            pygame.draw.line(s, (150, 140, 176), (body.x, body.y + k * body.h // 5), (body.right, body.y + k * body.h // 5), 1)
        pygame.draw.rect(s, (70, 60, 90), body, 2)
        pygame.draw.rect(s, (255, 226, 120), (x - .07 * r, y - .95 * r, .14 * r, .26 * r))
        pygame.draw.rect(s, (255, 226, 120), (x - .07 * r, y - .4 * r, .14 * r, .26 * r))
        pygame.draw.rect(s, (120, 110, 140), (x - .55 * r, y - 1.32 * r, 1.1 * r, .13 * r))
        roof = [(x - .6 * r, y - 1.3 * r), (x + .6 * r, y - 1.3 * r), (x + .05 * r, y - 2.2 * r)]
        pygame.draw.polygon(s, (112, 72, 168), roof)
        pygame.draw.polygon(s, (60, 36, 100), roof, 2)
        pygame.draw.line(s, col, (x - .42 * r, y - 1.55 * r), (x + .46 * r, y - 1.55 * r), max(2, int(.1 * r)))
        for dx, dy in ((-.18, -1.45), (.12, -1.8), (-.05, -1.7)):
            pygame.draw.circle(s, (255, 230, 120), (int(x + dx * r), int(y + dy * r)), max(1, int(.04 * r)))
        pygame.draw.circle(s, (150, 110, 230), (int(x + .05 * r), int(y - 2.32 * r)), max(3, int(.24 * r)))
        pygame.draw.circle(s, (120, 200, 255), (int(x + .05 * r), int(y - 2.32 * r)), max(2, int(.15 * r)))
        pygame.draw.circle(s, (245, 252, 255), (int(x + .05 * r), int(y - 2.32 * r)), max(1, int(.07 * r)))
        pygame.draw.rect(s, (58, 40, 28), (x - .13 * r, y + .02 * r, .26 * r, .3 * r))
    elif kind == "sawmill":
        body = pygame.Rect(x - int(.9 * r), y - int(.2 * r), int(1.8 * r), int(.8 * r))
        pygame.draw.rect(s, (176, 132, 82), body)
        for k in range(1, 9):
            pygame.draw.line(s, (146, 106, 62), (body.x + k * body.w // 9, body.y), (body.x + k * body.w // 9, body.bottom), 1)
        pygame.draw.rect(s, (70, 46, 26), body, 2)
        roof = [(x - 1.05 * r, y - .2 * r), (x + 1.05 * r, y - .2 * r), (x + .8 * r, y - .75 * r), (x - .8 * r, y - .75 * r)]
        pygame.draw.polygon(s, (110, 72, 44), roof)
        pygame.draw.polygon(s, (60, 38, 22), roof, 2)
        pygame.draw.line(s, col, (x - .8 * r, y - .62 * r), (x + .8 * r, y - .62 * r), max(2, int(.1 * r)))
        sc = (int(x - .35 * r), int(y + .25 * r))
        pygame.draw.circle(s, (190, 194, 200), sc, max(3, int(.3 * r)))
        pygame.draw.circle(s, (110, 114, 120), sc, max(3, int(.3 * r)), 2)
        for a in range(0, 360, 45):
            pygame.draw.line(s, (110, 114, 120), sc, (sc[0] + math.cos(math.radians(a)) * .3 * r,
                                                       sc[1] + math.sin(math.radians(a)) * .3 * r), 1)
        for dx, dy in ((.55, .45), (.85, .45), (.7, .2)):
            c = (int(x + dx * r), int(y + dy * r))
            pygame.draw.circle(s, (150, 104, 60), c, max(3, int(.16 * r)))
            pygame.draw.circle(s, (206, 160, 104), c, max(2, int(.09 * r)))
    elif kind == "storage":
        body = pygame.Rect(x - int(.8 * r), y - int(.3 * r), int(1.6 * r), int(.9 * r))
        pygame.draw.rect(s, (150, 148, 140), body)
        for k in range(1, 4):
            pygame.draw.line(s, (126, 124, 118), (body.x, body.y + k * body.h // 4), (body.right, body.y + k * body.h // 4), 1)
        pygame.draw.rect(s, (70, 68, 64), body, 2)
        pygame.draw.ellipse(s, (226, 184, 52), (x - .85 * r, y - .95 * r, 1.7 * r, 1.2 * r))
        pygame.draw.ellipse(s, (150, 112, 24), (x - .85 * r, y - .95 * r, 1.7 * r, 1.2 * r), 2)
        pygame.draw.rect(s, (150, 148, 140), (x - .85 * r, y - .3 * r, 1.7 * r, .12 * r))
        pygame.draw.rect(s, col, (x - .8 * r, y - .3 * r, 1.6 * r, .09 * r))
        pygame.draw.rect(s, (210, 170, 60), (x - .22 * r, y + .0 * r, .44 * r, .6 * r))
        pygame.draw.rect(s, (110, 80, 20), (x - .22 * r, y + .0 * r, .44 * r, .6 * r), 2)
        pygame.draw.circle(s, (110, 80, 20), (int(x), int(y + .3 * r)), max(2, int(.05 * r)))
        for dx, dy in ((-.6, .7), (.55, .7), (.75, .62), (-.8, .62)):
            c = (int(x + dx * r), int(y + dy * r))
            pygame.draw.circle(s, (240, 196, 50), c, max(2, int(.1 * r)))
            pygame.draw.circle(s, (255, 236, 140), (c[0] - 1, c[1] - 1), max(1, int(.04 * r)))
    elif kind == "yard":
        pier = pygame.Rect(x - int(1.1 * r), y + int(.15 * r), int(2.2 * r), int(.5 * r))
        pygame.draw.rect(s, (150, 112, 70), pier)
        for k in range(1, 11):
            pygame.draw.line(s, (112, 80, 48), (pier.x + k * pier.w // 11, pier.y), (pier.x + k * pier.w // 11, pier.bottom), 1)
        pygame.draw.rect(s, (70, 46, 26), pier, 2)
        for dx in (-1.05, -0.35, 0.35, 1.05):
            pygame.draw.rect(s, (82, 56, 32), (x + dx * r - 3, y + .55 * r, 6, int(.22 * r)))
        hull = [(x - .75 * r, y - .1 * r), (x + .85 * r, y - .2 * r), (x + .55 * r, y + .35 * r), (x - .5 * r, y + .35 * r)]
        pygame.draw.polygon(s, (132, 92, 54), hull)
        pygame.draw.polygon(s, (66, 42, 24), hull, 2)
        for dx in (-.5, -.15, .2, .55):
            pygame.draw.line(s, (176, 132, 80), (x + dx * r, y - .1 * r), (x + dx * r, y - .55 * r), max(2, int(.05 * r)))
        pygame.draw.line(s, (176, 132, 80), (x - .6 * r, y - .55 * r), (x + .65 * r, y - .6 * r), max(2, int(.05 * r)))
        pygame.draw.rect(s, (110, 80, 50), (x + .85 * r, y - .95 * r, int(.1 * r) + 1, int(1.1 * r)))
        pygame.draw.line(s, (110, 80, 50), (x + .9 * r, y - .95 * r), (x + .2 * r, y - .85 * r), max(2, int(.06 * r)))
        pygame.draw.line(s, (60, 40, 20), (x + .25 * r, y - .85 * r), (x + .25 * r, y - .45 * r), 1)
        pygame.draw.circle(s, (60, 40, 20), (int(x + .25 * r), int(y - .42 * r)), max(2, int(.05 * r)))
        shed = pygame.Rect(x - int(1.1 * r), y - int(.5 * r), int(.55 * r), int(.65 * r))
        pygame.draw.rect(s, (160, 118, 72), shed)
        pygame.draw.rect(s, (70, 46, 26), shed, 2)
        sr = [(x - 1.2 * r, y - .5 * r), (x - .45 * r, y - .5 * r), (x - .82 * r, y - .95 * r)]
        pygame.draw.polygon(s, col, sr)
        pygame.draw.polygon(s, dark, sr, 2)
    v = (s.convert_alpha(), ax, ay)
    SPR[key] = v
    return v


def prewarm_sprites():
    """Создаём все спрайты заранее, чтобы не было подлагов в бою."""
    for team in ("p", "e"):
        for kind in KINDS:
            for face in (1, -1):
                if kind in SHIPS:
                    for fr in range(4):
                        ship_sprite(kind, team, face, fr)
                else:
                    carries = (0, 1, 2) if kind == "peasant" else (0,)
                    poses = (0, 1) if kind in FIGHTERS else (0,)
                    for fr in range(-1, NF):
                        for c in carries:
                            for po in poses:
                                troop_sprite(kind, team, face, fr, c, po)
        for bk in BT:
            building_sprite(bk, team)
    for v in range(3):
        tree_sprite(v)
    gold_sprite()


# ======================================================================
#                                 ИГРА
# ======================================================================
class Game:
    def __init__(self):
        screen.fill((14, 48, 108))
        text("Создание мира...", F_BIG, (255, 255, 255), center=(SW // 2, SH // 2))
        pygame.display.flip()
        self.build_terrain()
        prewarm_sprites()
        self.mm_size = int(112 * U)
        self.mm_rect = pygame.Rect(SW - self.mm_size - int(6 * U), int(34 * U), self.mm_size, self.mm_size)
        self.mm_img = pygame.transform.smoothscale(self.map, (self.mm_size, self.mm_size))
        self.bg_key, self.bg_fast, self.bg_surf, self.bg_pos = None, True, None, (0, 0)
        self.hud_bg = pygame.Surface((SW, int(30 * U)), pygame.SRCALPHA)
        self.hud_bg.fill((0, 0, 0, 170))
        self.ov = pygame.Surface((SW, SH), pygame.SRCALPHA)
        self.ov.fill((0, 0, 0, 170))
        self.fields = OrderedDict()
        self.jobs = OrderedDict()
        self.tgrid = {}
        self.items = []
        self.reset()

    # ---------- ландшафт ----------
    def build_terrain(self):
        rnd = random.Random(11)
        G = GN
        n1, n2, n3 = Noise(rnd, 5), Noise(rnd, 11), Noise(rnd, 26)
        nm, ng = Noise(rnd, 9), Noise(rnd, 80)
        h = [[0.0] * G for _ in range(G)]
        grain = [[0.0] * G for _ in range(G)]
        for j in range(G):
            wy = (j + 0.5) * CELL
            v = (j + 0.5) / G
            for i in range(G):
                wx = (i + 0.5) * CELL
                u = (i + 0.5) / G
                f = -9.0
                for cx, cy, rx, ry in CONT:
                    d = math.hypot((wx - cx) / rx, (wy - cy) / ry)
                    if 1 - d > f:
                        f = 1 - d
                n = 0.5 * n1.at(u, v) + 0.3 * n2.at(u, v) + 0.2 * n3.at(u, v)
                c = f + (n - 0.5) * 1.1
                grain[j][i] = ng.at(u, v) - 0.5
                land = c - SEA
                if land > 0:
                    e = min(land, 0.4)
                    sm = max(0.0, min(1.0, (0.62 - f) / 0.15))
                    e += max(0.0, nm.at(u, v) - 0.58) * 2.2 * sm
                    h[j][i] = SEA + e
                else:
                    h[j][i] = c
        self.h = h

        small = pygame.Surface((G, G), 0, 32)
        for j in range(G):
            for i in range(G):
                e = h[j][i]
                if e <= SEA:
                    t = min(1.0, (SEA - e) / 0.8) ** 0.55
                    col = lerp(SHALLOW, MIDSEA, t * 2) if t < 0.5 else lerp(MIDSEA, DEEPSEA, (t - 0.5) * 2)
                    if e > SEA - 0.03:
                        col = lerp(col, (232, 246, 246), 0.6 * (1 - (SEA - e) / 0.03))
                else:
                    a = e - SEA
                    col = ramp(a, LAND_STOPS)
                    nw = max(SEA, h[max(0, j - 1)][max(0, i - 1)])
                    se = max(SEA, h[min(G - 1, j + 1)][min(G - 1, i + 1)])
                    k = 1.0 + max(-0.28, min(0.28, (nw - se) * 6.0))
                    col = cl(col, k, grain[j][i] * (34 if a < 0.5 else 16))
                small.set_at((i, j), col)
        big = pygame.transform.smoothscale(small, (MAPPX, MAPPX))

        for _ in range(1100):
            px, py = rnd.randrange(MAPPX - 20), rnd.randrange(MAPPX)
            if SEA - 0.7 < self.elev(px / MS, py / MS) < SEA - 0.05:
                pygame.draw.line(big, (150, 205, 225), (px, py), (px + rnd.randint(5, 12), py), 1)

        peaks = []
        for j in range(1, G - 1):
            for i in range(1, G - 1):
                a = h[j][i] - SEA
                if a > 0.48 and rnd.random() < 0.15:
                    peaks.append(((j + rnd.random()) * CELL, (i + rnd.random()) * CELL, a))
        peaks.sort()
        for wy, wx, a in peaks:
            px, py = wx * MS, wy * MS
            w = rnd.uniform(22, 40) * (0.8 + a)
            ht = w * 0.95
            pygame.draw.polygon(big, (92, 88, 84), [(px - w / 2, py + 2), (px, py - ht), (px + w / 2, py + 2)], 0)
            pygame.draw.polygon(big, (160, 154, 146), [(px - w / 2, py), (px, py - ht), (px - w * 0.05, py)], 0)
            pygame.draw.polygon(big, (112, 106, 100), [(px, py), (px, py - ht), (px + w / 2, py)], 0)
            if a > 0.6:
                pygame.draw.polygon(big, (246, 248, 252),
                                    [(px - w * 0.15, py - ht * 0.7), (px, py - ht), (px + w * 0.15, py - ht * 0.7),
                                     (px + w * 0.05, py - ht * 0.78), (px - w * 0.04, py - ht * 0.68)], 0)
        self.map = big.convert()

        # крупная сетка для поиска пути: клетка — суша или море
        self.land_ok = [False] * (PG * PG)
        for j in range(PG):
            for i in range(PG):
                c = 0
                for dj in (0, 1):
                    row = h[2 * j + dj]
                    for di in (0, 1):
                        if row[2 * i + di] > SEA:
                            c += 1
                self.land_ok[j * PG + i] = c >= 2
        self.sea_ok = [not v for v in self.land_ok]
        self.adj_land = self.build_adj(self.land_ok)
        self.adj_sea = self.build_adj(self.sea_ok)
        self.lcomp = self.label(self.land_ok)
        self.scomp = self.label(self.sea_ok)
        cnt = {}
        for c in self.scomp:
            if c >= 0:
                cnt[c] = cnt.get(c, 0) + 1
        self.main_sea = max(cnt, key=cnt.get)

    def build_adj(self, ok):
        """Список соседей для каждой проходимой клетки (считается один раз)."""
        adj = [None] * (PG * PG)
        for c in range(PG * PG):
            if not ok[c]:
                continue
            cx, cy = c % PG, c // PG
            lst = []
            for dx, dy in DIRS8:
                nx, ny = cx + dx, cy + dy
                if 0 <= nx < PG and 0 <= ny < PG:
                    m = ny * PG + nx
                    if ok[m]:
                        if dx and dy and not (ok[cy * PG + nx] and ok[ny * PG + cx]):
                            continue
                        lst.append(m)
            adj[c] = lst
        return adj

    def label(self, ok):
        comp = [-1] * (PG * PG)
        n = 0
        for s0 in range(PG * PG):
            if ok[s0] and comp[s0] == -1:
                comp[s0] = n
                st = [s0]
                while st:
                    c = st.pop()
                    cx, cy = c % PG, c // PG
                    for dx, dy in DIRS8:
                        nx, ny = cx + dx, cy + dy
                        if 0 <= nx < PG and 0 <= ny < PG:
                            m = ny * PG + nx
                            if comp[m] == -1 and ok[m]:
                                if dx and dy and not (ok[cy * PG + nx] and ok[ny * PG + cx]):
                                    continue
                                comp[m] = n
                                st.append(m)
                n += 1
        return comp

    def elev(self, x, y):
        i = min(GN - 1, max(0, int(x / CELL)))
        j = min(GN - 1, max(0, int(y / CELL)))
        return self.h[j][i]

    def is_water(self, x, y):
        return self.elev(x, y) <= SEA

    def ok_pos(self, x, y, ship):
        e = self.elev(x, y)
        return (e <= SEA + 0.02) if ship else (e > SEA)

    def nearest_cell(self, x, y, ship, maxr=40):
        ok = self.sea_ok if ship else self.land_ok
        i = min(PG - 1, max(0, int(x / PC)))
        j = min(PG - 1, max(0, int(y / PC)))
        if ok[j * PG + i]:
            return (i, j)
        for r in range(1, maxr + 1):
            best, bd = None, 1e18
            for dj in range(-r, r + 1):
                jj = j + dj
                if jj < 0 or jj >= PG:
                    continue
                rng = range(-r, r + 1) if abs(dj) == r else (-r, r)
                for di in rng:
                    ii = i + di
                    if 0 <= ii < PG and ok[jj * PG + ii]:
                        cx, cy = ii * PC + PC / 2 - x, jj * PC + PC / 2 - y
                        d = cx * cx + cy * cy
                        if d < bd:
                            bd, best = d, (ii, jj)
            if best:
                return best
        return None

    def cell_pt(self, c):
        return (c[0] * PC + PC / 2, c[1] * PC + PC / 2)

    def lcomp_at(self, x, y):
        c = self.nearest_cell(x, y, False, 4)
        return self.lcomp[c[1] * PG + c[0]] if c else -2

    def coast_ok(self, x, y, r):
        for dx, dy in ((0, 0), (.45 * r, 0), (-.45 * r, 0), (0, .45 * r), (0, -.45 * r)):
            if self.elev(x + dx, y + dy) - SEA <= 0.05:
                return False
        for a in range(8):
            ang = a * math.pi / 4
            if self.is_water(x + math.cos(ang) * 1.15 * r, y + math.sin(ang) * 1.15 * r):
                c = self.nearest_cell(x, y, True, 5)
                return bool(c) and self.scomp[c[1] * PG + c[0]] == self.main_sea
        return False

    def find_coast(self, cx, cy, rmin, rmax):
        r = BT["yard"]["r"]
        for rad in range(rmin, rmax, 40):
            for k in range(36):
                a = k / 36 * 6.2832 + rad * 0.37
                x, y = cx + math.cos(a) * rad, cy + math.sin(a) * rad
                if (60 < x < WORLD - 60 and 60 < y < WORLD - 60 and self.coast_ok(x, y, r) and
                        all(math.hypot(b.x - x, b.y - y) >= b.r + r + 40 for b in self.buildings)):
                    return x, y
        return None

    # ---------- пространственная сетка ресурсов ----------
    def add_node(self, n):
        self.nodes.append(n)
        self.ngrid.setdefault((int(n.x) // NB, int(n.y) // NB), []).append(n)

    def nodes_near(self, x, y, rad):
        out = []
        for gx in range(int(x - rad) // NB, int(x + rad) // NB + 1):
            for gy in range(int(y - rad) // NB, int(y + rad) // NB + 1):
                out.extend(self.ngrid.get((gx, gy), ()))
        return out

    def tree_ok(self, x, y):
        a = self.elev(x, y) - SEA
        if not (0.1 < a < 0.5):
            return False
        if any(math.hypot(b.x - x, b.y - y) < b.r + 90 for b in self.buildings):
            return False
        return all(math.hypot(n.x - x, n.y - y) >= n.r + (40 if n.res == "gold" else 14)
                   for n in self.nodes_near(x, y, 60))

    # ---------- старт ----------
    def reset(self):
        self.gold, self.wood = 250, 150
        self.egold, self.ebuy = 200.0, 0.0
        self.wave_t, self.wave_size = 70.0, 5
        self.ew, self.ew_ship, self.ew_units, self.ew_timer = 0, None, [], 0.0
        self.state = 0                      # 0 игра, 1 победа, 2 поражение
        self.placing, self.menu = None, None
        self.msg, self.msg_t = "", 0.0
        self.time, self.uid, self.bfs_budget = 0.0, 0, 2
        self.troops, self.sel, self.selb, self.fx = [], [], None, []
        self.fields.clear()
        self.jobs.clear()
        self.nodes, self.ngrid, self.dirty = [], {}, False
        self.landing = None

        self.pc = Building(1500, 4200, "p", "castle")
        self.ec = Building(4500, 1700, "e", "castle")
        self.buildings = [self.pc, self.ec, Building(4240, 1620, "e", "barracks")]
        self.ey = None
        yc = self.find_coast(self.ec.x, self.ec.y, 300, 1500)
        if yc:
            self.ey = Building(yc[0], yc[1], "e", "yard")
            self.buildings.append(self.ey)
        for x, y, a in ((1660, 4050, 3000), (1350, 3980, 2000), (1150, 4450, 2500),
                        (4340, 1850, 3000), (4650, 1920, 2000), (4850, 1450, 2500),
                        (4450, 4480, 5000), (4780, 4700, 5000), (4600, 4330, 4000), (4560, 4900, 4000)):
            self.add_node(Node(x, y, "gold", a))
        rnd = random.Random(7)
        clusters, tries = 0, 0
        while clusters < 170 and tries < 9000:
            tries += 1
            cx, cy = rnd.uniform(100, WORLD - 100), rnd.uniform(100, WORLD - 100)
            if not self.tree_ok(cx, cy):
                continue
            clusters += 1
            for _ in range(rnd.randint(7, 16)):
                a, d = rnd.uniform(0, 6.28), rnd.uniform(0, 170)
                x, y = cx + math.cos(a) * d, cy + math.sin(a) * d
                if self.tree_ok(x, y):
                    self.add_node(Node(x, y, "wood", 200))
        for _ in range(3):
            self.spawn(self.pc, "peasant")
        for _ in range(2):
            self.spawn(self.pc, "footman")
        self.camx = self.pc.x - SW / (2 * Z)
        self.camy = self.pc.y - SH / (2 * Z)
        self.clamp()
        self.landing_pt()
        self.items = self.make_items()

    def clamp(self):
        self.camx = max(0, min(self.camx, max(0, WORLD - SW / Z)))
        self.camy = max(0, min(self.camy, max(0, WORLD - SH / Z)))

    def say(self, s):
        self.msg, self.msg_t = s, 2.5

    def spawn(self, b, kind):
        ship = kind in SHIPS
        x = y = None
        if ship:
            c = self.nearest_cell(b.x, b.y, True, 12)
            if c is None:
                return None
            x, y = self.cell_pt(c)
            x += random.uniform(-10, 10)
            y += random.uniform(-10, 10)
        else:
            for _ in range(16):
                a = random.uniform(0, 6.28)
                px, py = b.x + math.cos(a) * (b.r + 22), b.y + math.sin(a) * (b.r + 22)
                if self.ok_pos(px, py, False):
                    x, y = px, py
                    break
            if x is None:
                c = self.nearest_cell(b.x, b.y, False, 12)
                x, y = self.cell_pt(c) if c else (b.x, b.y)
        t = Troop(x, y, b.team, kind)
        t.uid = self.uid
        self.uid += 1
        self.troops.append(t)
        if b.team == "p" and kind == "peasant":
            lc = self.lcomp_at(t.x, t.y)
            golds = [n for n in self.nodes if n.res == "gold" and n.alive and self.lcomp_at(n.x, n.y) == lc]
            if golds:
                t.target = min(golds, key=lambda n: t.dist(n))
                t.st = "gather"
        return t

    def army_count(self, team):
        n = sum(1 for t in self.troops if t.team == team and not t.gone)
        n += sum(len(t.cargo) for t in self.troops if t.team == team and t.ship)
        return n

    # ======================= ПОИСК ПУТИ =======================
    def clear(self, x0, y0, x1, y1, ship):
        dx, dy = x1 - x0, y1 - y0
        n = min(300, int(math.hypot(dx, dy) / 30))
        for k in range(1, n + 1):
            f = k / (n + 1)
            if not self.ok_pos(x0 + dx * f, y0 + dy * f, ship):
                return False
        return True

    def field(self, gx, gy, ship):
        """Готовая карта пути или None (тогда её считают порциями по кадрам)."""
        key = (ship, gx, gy)
        f = self.fields.get(key)
        if f is not None:
            self.fields.move_to_end(key)
            return f
        if key not in self.jobs and len(self.jobs) < 8:
            self.jobs[key] = self.bfs_job(key, gx, gy, ship)
        return None

    def bfs_job(self, key, gx, gy, ship):
        adj = self.adj_sea if ship else self.adj_land
        parent = [-1] * (PG * PG)
        g = gy * PG + gx
        parent[g] = g
        dq = deque([g])
        n = 0
        pop, push = dq.popleft, dq.append
        while dq:
            c = pop()
            for m in adj[c]:
                if parent[m] == -1:
                    parent[m] = c
                    push(m)
            n += 1
            if not n & 511:
                yield
        self.fields[key] = parent
        if len(self.fields) > 24:
            self.fields.popitem(last=False)

    def pump_fields(self):
        """Считаем карты пути не дольше FIELD_BUDGET за кадр — без фризов."""
        if not self.jobs:
            return
        t0 = time.perf_counter()
        while self.jobs:
            key = next(iter(self.jobs))
            gen = self.jobs[key]
            try:
                while True:
                    next(gen)
                    if time.perf_counter() - t0 > FIELD_BUDGET:
                        return
            except StopIteration:
                del self.jobs[key]

    def field_step(self, t, x, y):
        ship = t.ship
        key = (int(x) // 10, int(y) // 10)
        if t.gkey != key:
            t.gkey = key
            t.gcell = self.nearest_cell(x, y, ship)
        g = t.gcell
        if g is None:
            return None
        ck = (int(t.x) // PC, int(t.y) // PC)
        if t.ckey != ck:
            t.ckey = ck
            t.ccell = self.nearest_cell(t.x, t.y, ship, 6)
        cur = t.ccell
        if cur is None:
            return None
        comp = self.scomp if ship else self.lcomp
        ci, gi = cur[1] * PG + cur[0], g[1] * PG + g[0]
        if comp[ci] != comp[gi]:
            return None
        if ci == gi:
            return (x, y)
        f = self.field(g[0], g[1], ship)
        if f is None:
            return WAIT
        p = f[ci]
        if p < 0:
            return None
        if p == ci:
            return (x, y)
        return (p % PG * PC + PC / 2, p // PG * PC + PC / 2)

    def step_to(self, t, x, y, dt):
        dx, dy = x - t.x, y - t.y
        dd = math.hypot(dx, dy)
        if dd < 0.01:
            return True
        s = min(t.k["speed"] * dt, dd)
        mx, my = dx / dd * s, dy / dd * s
        ship = t.ship
        nx, ny = t.x + mx, t.y + my
        if not self.ok_pos(nx, ny, ship):
            if self.ok_pos(nx, t.y, ship):
                ny = t.y
            elif self.ok_pos(t.x, ny, ship):
                nx = t.x
            else:
                return False
        t.x, t.y = nx, ny
        t.moving = True
        t.anim += dt * 12
        if abs(dx) > 0.5:
            t.face = 1 if dx > 0 else -1
        return True

    def go(self, t, x, y, dt, stop):
        """Идти к точке. True — пришли или пути нет (t.nopath)."""
        if math.hypot(x - t.x, y - t.y) <= stop:
            t.stuck = 0
            return True
        t.nopath = False
        t.pcd -= dt
        if t.pcd <= 0:
            t.pcd = 0.35 + random.random() * 0.2
            t.direct = self.clear(t.x, t.y, x, y, t.ship)
        if t.direct:
            wx, wy = x, y
        else:
            w = self.field_step(t, x, y)
            if w is None:
                t.nopath = True
                return True
            if w is WAIT:
                return False
            wx, wy = w
        if self.step_to(t, wx, wy, dt):
            t.stuck = 0
        else:
            t.stuck += dt
            if t.stuck > 0.5:
                t.stuck = 0
                if t.direct:
                    t.direct, t.pcd = False, 1.0
                else:
                    t.nopath = True
                    return True
        return False

    def chase_goal(self, t, e):
        e_ship = isinstance(e, Troop) and e.ship
        if t.ship:
            if e_ship:
                return (e.x, e.y)
            c = self.nearest_cell(e.x, e.y, True, 40)
        else:
            if not e_ship:
                return (e.x, e.y)
            c = self.nearest_cell(e.x, e.y, False, 40)
        return self.cell_pt(c) if c else None

    # ======================= ЛОГИКА =======================
    def troops_near(self, x, y, rad):
        out = []
        g = self.tgrid
        for gx in range(int(x - rad) // TG, int(x + rad) // TG + 1):
            for gy in range(int(y - rad) // TG, int(y + rad) // TG + 1):
                lst = g.get((gx, gy))
                if lst:
                    out.extend(lst)
        return out

    def nearest_enemy(self, t, rng):
        best, bd = None, rng
        melee = t.k["rng"] < 60
        for o in self.troops_near(t.x, t.y, rng):
            if o.team != t.team and o.alive and not o.gone:
                if melee and o.ship and not t.ship:
                    continue
                d = t.dist(o)
                if d < bd:
                    bd, best = d, o
        if best:
            return best
        for b in self.buildings:
            if b.team != t.team and b.alive:
                d = t.dist(b) - b.r
                if d < bd:
                    bd, best = d, b
        return best

    def fire(self, t, e):
        k = t.k
        t.cd = k["cd"]
        kind = t.kind
        e.hp -= k["dmg"]
        if kind == "mage":
            for o in self.troops_near(e.x, e.y, 50):
                if (o is not e and o.team != t.team and o.alive and not o.gone and
                        math.hypot(o.x - e.x, o.y - e.y) < 50):
                    o.hp -= k["dmg"] * 0.6
            self.fx.append(["orb", t.x, t.y - 12, e.x, e.y - 8, 0.0, 0.35])
            self.fx.append(["boom", e.x, e.y, e.x, e.y, -1.0, 0.35])
        elif kind == "archer":
            self.fx.append(["arrow", t.x, t.y - 8, e.x, e.y - 8, 0.0, 0.25])
        elif kind == "warship":
            self.fx.append(["ball", t.x, t.y - 10, e.x, e.y - 6, 0.0, 0.5])

    def heal_tick(self, t, dt):
        t.heal_cd -= dt
        if t.heal_cd > 0:
            return
        best, br = None, 1.0
        for o in self.troops_near(t.x, t.y, 115):
            if (o.team == t.team and o is not t and o.alive and not o.gone and not o.ship and
                    o.hp < o.max and abs(o.x - t.x) < 115 and abs(o.y - t.y) < 115 and
                    math.hypot(o.x - t.x, o.y - t.y) <= 110):
                r = o.hp / o.max
                if r < br:
                    br, best = r, o
        if best:
            best.hp = min(best.max, best.hp + 10)
            t.heal_cd = 1.0
            self.fx.append(["plus", best.x, best.y - 14, best.x, best.y - 14, 0.0, 0.6])
        else:
            t.heal_cd = 0.4

    def dropoff(self, t):
        lc = self.lcomp_at(t.x, t.y)
        best, bd = None, 1e18
        for b in self.buildings:
            if b.team == t.team and b.alive and t.ctype in ACCEPTS.get(b.kind, ()):
                d = t.dist(b)
                if d < bd:
                    if b.comp is None:
                        b.comp = self.lcomp_at(b.x, b.y)
                    if b.comp == lc:
                        bd, best = d, b
        return best

    def unload(self, s, force_near=160):
        if not s.cargo:
            return False
        base = self.nearest_cell(s.x, s.y, False, 6)
        if base is None:
            return False
        bx, by = self.cell_pt(base)
        if math.hypot(bx - s.x, by - s.y) > force_near:
            return False
        for u in s.cargo:
            for _ in range(8):
                px, py = bx + random.uniform(-20, 20), by + random.uniform(-20, 20)
                if self.ok_pos(px, py, False):
                    break
            else:
                px, py = bx, by
            u.x, u.y = px, py
            u.gone, u.pcd, u.cgoal = False, 0.0, None
            u.target = None
            if s.drop is not None:
                u.tx, u.ty = s.drop
                if u.team == "p":
                    u.st, u.amove = "move", False
                else:
                    u.st, u.amove = "amove", True
            else:
                u.st = "idle"
            self.troops.append(u)
        s.cargo = []
        s.drop = None
        return True

    def step_troop(self, t, dt):
        t.cd -= dt
        t.scan -= dt
        t.moving = False
        k = t.k
        kind = t.kind
        if kind == "healer":
            self.heal_tick(t, dt)
        st = t.st
        if st == "move":
            if self.go(t, t.tx, t.ty, dt, 4):
                t.st = "idle"
                if t.ship and t.drop is not None:
                    if not self.unload(t):
                        t.drop = None
                elif t.nopath and t.team == "p":
                    self.say("Нет пути (нужен транспорт)")
        elif st == "amove":
            e = None
            if kind in FIGHTERS and t.scan <= 0:
                t.scan = 0.3 + random.random() * 0.15
                e = self.nearest_enemy(t, 300 if t.ship else 220)
            if e:
                t.target, t.st = e, "attack"
            elif self.go(t, t.tx, t.ty, dt, 8):
                t.st, t.amove = "idle", False
                if t.ship and t.drop is not None:
                    if not self.unload(t):
                        t.drop = None
        elif st == "attack":
            e = t.target
            if e is None or not e.alive or getattr(e, "gone", False):
                t.target = None
                t.st = "amove" if t.amove else "idle"
            else:
                d = t.dist(e)
                if d <= k["rng"] + e.r:
                    if abs(e.x - t.x) > 1:
                        t.face = 1 if e.x > t.x else -1
                    if t.cd <= 0:
                        self.fire(t, e)
                else:
                    t.cg -= dt
                    if t.cg <= 0 or t.cgoal is None:
                        t.cg = 0.5
                        t.cgoal = self.chase_goal(t, e)
                    if t.cgoal is None or self.go(t, t.cgoal[0], t.cgoal[1], dt, 6):
                        t.target = None
                        t.st = "amove" if t.amove else "idle"
                        t.scan = 1.0
                        t.cgoal = None
        elif st == "gather":
            n = t.target if isinstance(t.target, Node) else None
            if n is None or not n.alive:
                t.target = None
                t.st = "return" if t.carry > 0 else "idle"
            elif t.dist(n) > n.r + t.r + 6:
                if self.go(t, n.x, n.y, dt, 0) and t.dist(n) > n.r + t.r + 10:
                    t.st, t.target = ("return" if t.carry > 0 else "idle"), None
                    if t.team == "p":
                        self.say("Нет пути к ресурсу (нужен транспорт)")
            else:
                t.gather += dt
                if abs(n.x - t.x) > 1:
                    t.face = 1 if n.x > t.x else -1
                if t.gather >= 1:
                    t.gather = 0
                    got = min(10, n.amount)
                    n.amount -= got
                    t.carry += got
                    t.ctype = n.res
                    if n.amount <= 0:
                        n.hp = 0
                        self.dirty = True
                    if t.carry >= 30 or n.amount <= 0:
                        t.st = "return"
        elif st == "return":
            c = self.dropoff(t)
            if c is None:
                t.st = "idle"
            elif t.dist(c) > c.r + t.r + 6:
                if self.go(t, c.x, c.y, dt, 0) and t.dist(c) > c.r + t.r + 10:
                    t.st = "idle"
            else:
                if t.ctype == "gold":
                    self.gold += t.carry
                else:
                    self.wood += t.carry
                t.carry = 0
                n = t.target
                t.st = "gather" if isinstance(n, Node) and n.alive else "idle"
        elif st == "board":
            s = t.target
            if s is None or not s.alive:
                t.st, t.target = "idle", None
            elif t.dist(s) <= 95:
                if len(s.cargo) < s.k.get("cap", 0):
                    s.cargo.append(t)
                    t.gone = True
                    t.st, t.target = "idle", None
                    if t.team == "p":
                        self.sel = [x for x in self.sel if x is not t]
                else:
                    if t.team == "p":
                        self.say("Транспорт заполнен")
                    t.st, t.target = "idle", None
            else:
                t.cg -= dt
                if t.cgoal is None or t.cg <= 0:
                    t.cg = 0.5
                    c = self.nearest_cell(s.x, s.y, False, 6)
                    t.cgoal = self.cell_pt(c) if c else None
                if t.cgoal is None or self.go(t, t.cgoal[0], t.cgoal[1], dt, 6):
                    if t.dist(s) > 95:
                        if t.team == "p":
                            self.say("Транспорт далеко от берега")
                        t.st, t.target = "idle", None
        else:  # idle
            if kind in FIGHTERS and t.scan <= 0:
                t.scan = 0.3 + random.random() * 0.15
                e = self.nearest_enemy(t, 300 if t.ship else 220)
                if e:
                    t.target, t.st = e, "attack"
            elif kind == "healer":
                if t.scan <= 0:
                    t.scan = 0.5
                    t.seek = None
                    bd = 300
                    for o in self.troops_near(t.x, t.y, 300):
                        if (o.team == t.team and o is not t and o.alive and not o.gone and not o.ship and
                                o.hp < o.max):
                            d = t.dist(o)
                            if d < bd:
                                bd, t.seek = d, o
                s = t.seek
                if s is not None and s.alive and not s.gone and s.hp < s.max and t.dist(s) > 80:
                    self.go(t, s.x, s.y, dt, 80)

    # ---------- ИИ врага ----------
    def landing_pt(self):
        if self.landing is None:
            lc = self.lcomp_at(self.pc.x, self.pc.y)
            best, bd = None, 1e18
            for j in range(1, PG - 1):
                for i in range(1, PG - 1):
                    idx = j * PG + i
                    if self.scomp[idx] != self.main_sea:
                        continue
                    ok = False
                    for dx, dy in DIRS8:
                        m = (j + dy) * PG + i + dx
                        if self.land_ok[m] and self.lcomp[m] == lc:
                            ok = True
                            break
                    if ok:
                        p = self.cell_pt((i, j))
                        d = math.hypot(p[0] - self.pc.x, p[1] - self.pc.y)
                        if d < bd:
                            bd, best = d, p
            self.landing = best or False
        return self.landing or None

    def enemy_ai(self, dt):
        self.egold += 8 * dt
        self.ebuy -= dt
        eb = next((b for b in self.buildings if b.team == "e" and b.kind == "barracks" and b.alive), None)
        ey = self.ey if (self.ey and self.ey.alive) else None
        if self.ebuy <= 0:
            self.ebuy = 2.5
            if ey and len(ey.queue) < 1:
                tr = sum(1 for t in self.troops if t.team == "e" and t.kind == "transport") + ey.queue.count("transport")
                ws = sum(1 for t in self.troops if t.team == "e" and t.kind == "warship")
                if tr < 1 and self.egold >= 120:
                    self.egold -= 120
                    ey.queue.append("transport")
                    self.ebuy = 1.0
                    ey = None
                elif tr >= 1 and ws < 3 and self.egold >= 150 and random.random() < 0.5:
                    self.egold -= 150
                    ey.queue.append("warship")
                    ey = None
            if eb and len(eb.queue) < 3 and self.army_count("e") + len(eb.queue) < ENEMY_CAP:
                r = random.random()
                k = "footman" if r < 0.5 else ("archer" if r < 0.8 else ("mage" if r < 0.93 else "healer"))
                if self.egold >= KINDS[k]["gold"]:
                    self.egold -= KINDS[k]["gold"]
                    eb.queue.append(k)
        # десант
        if self.ew == 0:
            self.wave_t -= dt
            if self.wave_t <= 0:
                ship = next((t for t in self.troops if t.team == "e" and t.kind == "transport" and
                             not t.cargo and t.st == "idle"), None)
                idle = [t for t in self.troops if t.team == "e" and t.kind in LAND_ARMY and
                        t.st == "idle" and not t.gone]
                need = min(self.wave_size, 8)
                if ship and len(idle) >= need and self.pc.alive and self.landing_pt():
                    idle.sort(key=lambda u: u.dist(ship))
                    self.ew_units = idle[:8]
                    for u in self.ew_units:
                        u.target, u.st, u.amove, u.pcd, u.cgoal = ship, "board", False, 0.0, None
                    self.ew, self.ew_ship, self.ew_timer = 1, ship, 50.0
                else:
                    self.wave_t = 4.0
        elif self.ew == 1:
            self.ew_timer -= dt
            s = self.ew_ship
            if s is None or not s.alive:
                self.ew, self.wave_t = 0, 30.0
            else:
                pending = [u for u in self.ew_units if u.alive and not u.gone and u.st == "board"]
                if not pending or self.ew_timer <= 0:
                    for u in pending:
                        u.st, u.target = "idle", None
                    if s.cargo:
                        lp = self.landing_pt()
                        s.tx, s.ty, s.st, s.drop, s.pcd = lp[0], lp[1], "move", (self.pc.x, self.pc.y), 0.0
                        for w in self.troops:
                            if w.team == "e" and w.kind == "warship":
                                w.tx, w.ty, w.st, w.amove, w.pcd = lp[0], lp[1], "amove", True, 0.0
                        self.ew, self.ew_timer = 2, 150.0
                    else:
                        self.ew, self.wave_t = 0, 20.0
        else:
            self.ew_timer -= dt
            s = self.ew_ship
            if s is None or not s.alive or (not s.cargo and s.st == "idle") or self.ew_timer <= 0:
                self.ew, self.wave_size, self.wave_t = 0, min(8, self.wave_size + 1), 55.0
                if s is not None and s.alive and ey:
                    c = self.nearest_cell(ey.x, ey.y, True, 12)
                    if c:
                        s.tx, s.ty = self.cell_pt(c)
                        s.st, s.drop, s.amove, s.pcd = "move", None, False, 0.0

    def update(self, dt):
        if self.state != 0:
            return
        self.time += dt
        self.pump_fields()
        tg = {}
        for t in self.troops:
            if not t.gone:
                tg.setdefault((int(t.x) // TG, int(t.y) // TG), []).append(t)
        self.tgrid = tg
        if self.msg_t > 0:
            self.msg_t -= dt
        for t in tuple(self.troops):
            if not t.gone and t.alive:
                self.step_troop(t, dt)
        # расталкивание юнитов (пространственная сетка)
        grid = {}
        for t in self.troops:
            if not t.gone:
                grid.setdefault((int(t.x) // 64, int(t.y) // 64), []).append(t)
        for (gx, gy), lst in grid.items():
            for a in lst:
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        for b in grid.get((gx + dx, gy + dy), ()):
                            if b.uid <= a.uid or b.ship != a.ship:
                                continue
                            ddx, ddy = b.x - a.x, b.y - a.y
                            m = a.r + b.r
                            if abs(ddx) >= m or abs(ddy) >= m:
                                continue
                            dd = math.hypot(ddx, ddy)
                            if 0.01 < dd < m:
                                k = (m - dd) / 2 / dd
                                ax_, ay_ = a.x - ddx * k, a.y - ddy * k
                                bx_, by_ = b.x + ddx * k, b.y + ddy * k
                                if self.ok_pos(ax_, ay_, a.ship) and self.ok_pos(bx_, by_, a.ship):
                                    a.x, a.y, b.x, b.y = ax_, ay_, bx_, by_
        for t in self.troops:
            t.x = max(10, min(WORLD - 10, t.x))
            t.y = max(10, min(WORLD - 10, t.y))
        for b in self.buildings:
            if b.queue:
                b.timer += dt
                if b.timer >= KINDS[b.queue[0]]["bt"]:
                    b.timer = 0
                    self.spawn(b, b.queue.pop(0))
        for f in self.fx:
            f[5] += dt / f[6]
        self.fx = [f for f in self.fx if f[5] < 1]
        self.enemy_ai(dt)
        self.troops = [t for t in self.troops if t.alive and not t.gone]
        self.buildings = [b for b in self.buildings if b.alive]
        if self.dirty:
            self.dirty = False
            self.nodes = [n for n in self.nodes if n.alive]
            for k in list(self.ngrid):
                self.ngrid[k] = [n for n in self.ngrid[k] if n.alive]
        self.sel = [t for t in self.sel if t.alive and not t.gone]
        if self.selb and not self.selb.alive:
            self.selb = None
        if not self.ec.alive:
            self.state = 1
        elif not self.pc.alive:
            self.state = 2
        self.items = self.make_items()

    # ---------- меню и кнопки ----------
    def afford(self, k):
        return self.gold >= k["gold"] and self.wood >= k.get("wood", 0)

    @staticmethod
    def cost(k):
        return "%dз %dд" % (k["gold"], k["wood"]) if k.get("wood") else "%dз" % k["gold"]

    def make_items(self):
        it = []
        if self.menu == "build":
            for bt in BUILD_LIST:
                info = BT[bt]
                it.append((info["title"], self.cost(info), (lambda bt=bt: self.start_place(bt)),
                           self.afford(info), self.placing == bt))
            it.append(("Назад", "", self.close_menu, True, False))
            return it
        if self.selb:
            for kind in BPROD.get(self.selb.kind, []):
                k = KINDS[kind]
                it.append((k["title"], self.cost(k), (lambda kind=kind: self.train(kind, self.selb)),
                           self.afford(k), False))
            it.append(("Закрыть", "", self.deselect, True, False))
            return it
        if any(t.kind == "transport" and t.cargo for t in self.sel):
            it.append(("Высадить", "у берега", self.unload_btn, True, False))
        it += [("Строить", "", self.open_build, True, False),
               ("Армия", "выбрать", self.sel_army, True, False),
               ("Флот", "выбрать", self.sel_fleet, True, False),
               ("Рабочие", "выбрать", self.sel_workers, True, False),
               ("Замок", "выбрать", self.sel_castle, True, False)]
        return it

    def bar_h(self):
        n = max(1, len(self.items))
        cols = min(4, n)
        return ((n + cols - 1) // cols) * BTN_H + int(4 * U)

    def bar_tap(self, sx, sy):
        self.items = self.make_items()
        n = len(self.items)
        if not n:
            return
        cols = min(4, n)
        top = SH - self.bar_h()
        col = min(cols - 1, int(sx / (SW / cols)))
        row = int((sy - top - 2 * U) / BTN_H)
        idx = max(0, row) * cols + col
        if idx < n:
            self.items[idx][2]()

    def open_build(self):
        self.menu, self.selb, self.placing = "build", None, None

    def close_menu(self):
        self.menu, self.placing = None, None

    def deselect(self):
        self.selb = None

    def sel_army(self):
        self.sel = [t for t in self.troops if t.team == "p" and t.kind in LAND_ARMY]
        self.selb = None

    def sel_fleet(self):
        self.sel = [t for t in self.troops if t.team == "p" and t.ship]
        self.selb = None

    def sel_workers(self):
        self.sel = [t for t in self.troops if t.team == "p" and t.kind == "peasant"]
        self.selb = None

    def sel_castle(self):
        c = self.pc if self.pc.alive else next((b for b in self.buildings if b.team == "p" and b.castle), None)
        if c:
            self.selb, self.sel = c, []
            self.camx, self.camy = c.x - SW / (2 * Z), c.y - SH / (2 * Z)
            self.clamp()

    def unload_btn(self):
        done = False
        for t in self.sel:
            if t.kind == "transport" and t.cargo:
                t.drop = None
                if self.unload(t, 130):
                    done = True
        if not done:
            self.say("Подплывите ближе к берегу")

    def start_place(self, bt):
        info = BT[bt]
        if not self.afford(info):
            self.say("Нужно: " + self.cost(info))
            return
        self.placing = None if self.placing == bt else bt
        if self.placing:
            self.say({"fort": "Коснитесь любой суши (дальше 700 от замков)",
                      "yard": "Коснитесь берега у моря"}.get(bt, "Коснитесь земли рядом с вашим замком"))

    def train(self, kind, b):
        k = KINDS[kind]
        if not self.afford(k):
            self.say("Не хватает ресурсов")
        elif len(b.queue) >= 5:
            self.say("Очередь заполнена")
        elif self.army_count("p") + len(b.queue) >= MAX_ARMY:
            self.say("Достигнут лимит войска")
        else:
            self.gold -= k["gold"]
            self.wood -= k["wood"]
            b.queue.append(kind)

    def can_place(self, bt, wx, wy):
        info = BT[bt]
        r = info["r"]
        if not (80 < wx < WORLD - 80 and 80 < wy < WORLD - 80):
            return False, "Здесь строить нельзя"
        if bt == "yard":
            if not self.coast_ok(wx, wy, r):
                return False, "Верфь строится на берегу моря"
        else:
            rr = min(r, 45)
            for dx, dy in ((0, 0), (rr, 0), (-rr, 0), (0, rr), (0, -rr)):
                if self.elev(wx + dx, wy + dy) - SEA <= 0.05:
                    return False, "Строить можно только на суше"
        castles = [b for b in self.buildings if b.castle]
        if bt == "fort":
            if not all(math.hypot(b.x - wx, b.y - wy) >= 700 for b in castles):
                return False, "Форт: не ближе 700 к другим замкам"
        elif not any(math.hypot(b.x - wx, b.y - wy) < info["zone"] for b in castles if b.team == "p"):
            return False, "Слишком далеко от вашего замка"
        if not all(math.hypot(b.x - wx, b.y - wy) >= b.r + r + 20 for b in self.buildings):
            return False, "Здесь занято"
        if any(math.hypot(n.x - wx, n.y - wy) < n.r + r * 0.9 for n in self.nodes_near(wx, wy, r + 60)):
            return False, "Мешают деревья или рудник"
        return True, ""

    def place(self, wx, wy):
        bt = self.placing
        ok, msg = self.can_place(bt, wx, wy)
        if not ok:
            self.say(msg)
            return
        info = BT[bt]
        self.gold -= info["gold"]
        self.wood -= info["wood"]
        self.buildings.append(Building(wx, wy, "p", bt))
        self.placing = None
        self.menu = None

    # ---------- ввод ----------
    def mm_goto(self, pos):
        wx = (pos[0] - self.mm_rect.x) / self.mm_size * WORLD
        wy = (pos[1] - self.mm_rect.y) / self.mm_size * WORLD
        self.camx = wx - SW / (2 * Z)
        self.camy = wy - SH / (2 * Z)
        self.clamp()

    def enemy_at(self, wx, wy):
        for t in self.troops:
            if t.team == "e" and not t.gone and math.hypot(t.x - wx, t.y - wy) <= t.r + 10:
                return t
        for b in self.buildings:
            if b.team == "e" and abs(b.x - wx) <= b.r and abs(b.y - wy) <= b.r:
                return b
        return None

    def order_sail(self, t, wx, wy):
        t.drop = None
        if self.is_water(wx, wy):
            t.tx, t.ty = wx, wy
        else:
            c = self.nearest_cell(wx, wy, True, 30)
            if c is None:
                return
            t.tx, t.ty = self.cell_pt(c)
            if t.kind == "transport":
                t.drop = (wx, wy)
        t.st = "move"

    def tap(self, sx, sy):
        if self.state != 0:
            self.reset()
            return
        if sy > SH - self.bar_h():
            self.bar_tap(sx, sy)
            return
        wx, wy = sx / Z + self.camx, sy / Z + self.camy
        if self.placing:
            self.place(wx, wy)
            return
        lands = [t for t in self.sel if not t.ship]
        if lands:
            for tr in self.troops:
                if (tr.team == "p" and tr.kind == "transport" and
                        math.hypot(tr.x - wx, tr.y - wy) <= tr.r + 14):
                    for t in lands:
                        t.target, t.st, t.amove, t.pcd, t.cgoal = tr, "board", False, 0.0, None
                    return
        for t in self.troops:
            if t.team == "p" and math.hypot(t.x - wx, t.y - wy) <= t.r + 10:
                self.sel, self.selb, self.menu, self.placing = [t], None, None, None
                return
        for b in self.buildings:
            if b.team == "p" and abs(b.x - wx) <= b.r and abs(b.y - wy) <= b.r:
                self.selb, self.sel, self.menu, self.placing = b, [], None, None
                return
        if not self.sel:
            self.selb = None
            return
        enemy = self.enemy_at(wx, wy)
        node = next((n for n in self.nodes_near(wx, wy, 40) if math.hypot(n.x - wx, n.y - wy) <= n.r + 8), None)
        water = self.is_water(wx, wy)
        warned = False
        for i, t in enumerate(self.sel):
            t.amove, t.pcd, t.cgoal, t.drop = False, 0.0, None, None
            if t.ship:
                if enemy and t.kind == "warship":
                    t.target, t.st = enemy, "attack"
                else:
                    self.order_sail(t, wx, wy)
            elif enemy and t.k["dmg"] > 0:
                t.target, t.st = enemy, "attack"
            elif node and t.kind == "peasant":
                t.target, t.st = node, "gather"
            elif water:
                if not warned:
                    self.say("Юниты не плавают: посадите их на транспорт")
                    warned = True
            else:
                a, rr = i * 2.4, 16 * math.sqrt(i)
                px, py = wx + math.cos(a) * rr, wy + math.sin(a) * rr
                if not self.ok_pos(px, py, False):
                    px, py = wx, wy
                t.tx, t.ty = px, py
                t.st = "move"

    # ---------- отрисовка ----------
    def tos(self, x, y):
        return int((x - self.camx) * Z), int((y - self.camy) * Z)

    def bar(self, e, w, x, y, up):
        if e.hp >= e.max:
            return
        ww = int(w * Z)
        yy = y - int(up * Z)
        h = max(3, int(2 * Z))
        pygame.draw.rect(screen, (0, 0, 0), (x - ww // 2 - 1, yy - 1, ww + 2, h + 2))
        pygame.draw.rect(screen, (0, 220, 0), (x - ww // 2, yy, int(ww * e.hp / e.max), h))

    def draw_bg(self, fast):
        view = pygame.Rect(int(self.camx * MS), int(self.camy * MS),
                           int(SW / Z * MS) + 2, int(SH / Z * MS) + 2).clip(pygame.Rect(0, 0, MAPPX, MAPPX))
        key = (view.x, view.y)
        if key != self.bg_key or (self.bg_fast and not fast):
            sub = self.map.subsurface(view)
            size = (int(view.w / MS * Z) + 1, int(view.h / MS * Z) + 1)
            if fast:
                self.bg_surf = pygame.transform.scale(sub, size)
            else:
                self.bg_surf = pygame.transform.smoothscale(sub, size)
            self.bg_key, self.bg_fast = key, fast
            self.bg_pos = (int((view.x / MS - self.camx) * Z), int((view.y / MS - self.camy) * Z))
        bp, bs = self.bg_pos, self.bg_surf
        if not (bp[0] <= 0 and bp[1] <= 0 and bp[0] + bs.get_width() >= SW and bp[1] + bs.get_height() >= SH):
            screen.fill((14, 48, 108))
        screen.blit(bs, bp)

    def draw(self, fast=False):
        self.draw_bg(fast)
        if self.placing and self.placing != "fort":
            zone = BT[self.placing]["zone"]
            for b in self.buildings:
                if b.castle and b.team == "p":
                    pygame.draw.circle(screen, (255, 255, 255), self.tos(b.x, b.y), int(zone * Z), 2)

        vis = pygame.Rect(-170, -230, SW + 340, SH + 460)
        items = []
        x0, y0 = self.camx - 100, self.camy - 140
        x1, y1 = self.camx + SW / Z + 100, self.camy + SH / Z + 100
        for gx in range(int(x0) // NB, int(x1) // NB + 1):
            for gy in range(int(y0) // NB, int(y1) // NB + 1):
                for n in self.ngrid.get((gx, gy), ()):
                    x, y = self.tos(n.x, n.y)
                    if vis.collidepoint(x, y):
                        items.append((y, 0, n, x))
        for b in self.buildings:
            x, y = self.tos(b.x, b.y)
            if vis.collidepoint(x, y):
                items.append((y, 1, b, x))
        for t in self.troops:
            x, y = self.tos(t.x, t.y)
            if vis.collidepoint(x, y):
                items.append((y, 2, t, x))
        items.sort(key=lambda it: it[0])
        selset = {id(t) for t in self.sel}
        for y, kind, o, x in items:
            if kind == 0:
                spr, ax, ay = gold_sprite() if o.res == "gold" else tree_sprite(o.v)
                screen.blit(spr, (x - ax, y - ay))
            elif kind == 1:
                self.draw_building(o, x, y)
            else:
                self.draw_troop(o, x, y, id(o) in selset)
        for y, kind, o, x in items:
            if kind == 1:
                self.bar(o, 70, x, y, o.r * (1.95 if o.castle else (2.3 if o.kind == "mage" else 1.2)))
            elif kind == 2:
                self.bar(o, 40 if o.ship else 26, x, y, o.r + (30 if o.ship else 12))

        for f in self.fx:
            self.draw_fx(f)

        self.draw_minimap()
        self.draw_hud()

    def draw_building(self, b, x, y):
        spr, ax, ay = building_sprite(b.kind, b.team)
        screen.blit(spr, (x - ax, y - ay))
        r = int(b.r * Z)
        if b is self.selb:
            pygame.draw.ellipse(screen, (255, 255, 255), (x - 1.35 * r, y + .2 * r, 2.7 * r, .8 * r), 3)
        if b.queue:
            w = int(60 * Z)
            yy = y + int(.75 * r) + int(4 * Z)
            pygame.draw.rect(screen, (0, 0, 0), (x - w // 2, yy, w, int(5 * Z)))
            frac = min(1.0, b.timer / KINDS[b.queue[0]]["bt"])
            pygame.draw.rect(screen, (255, 230, 0), (x - w // 2, yy, int(w * frac), int(5 * Z)))

    def draw_troop(self, t, x, y, selected):
        if t.ship:
            spr, ax, ay = ship_sprite(t.kind, t.team, t.face, int(self.time * 2 + t.uid) % 4)
            screen.blit(spr, (x - ax, y - ay))
            r = t.r * Z
            if selected:
                pygame.draw.ellipse(screen, (255, 255, 255), (x - 1.7 * r, y + .02 * r, 3.4 * r, .7 * r), 3)
            if t.cargo:
                text("%d/%d" % (len(t.cargo), t.k["cap"]), F_TAG, (255, 255, 255), center=(x, y - int(2.3 * r)))
            return
        if t.moving:
            fr = int((t.anim % 6.2832) / 6.2832 * NF) % NF
        else:
            fr = -1
        pose = 1 if (t.kind in FIGHTERS and t.st == "attack" and t.cd > t.k["cd"] - 0.25) else 0
        carry = 0 if t.carry <= 0 else (1 if t.ctype == "gold" else 2)
        spr, ax, ay = troop_sprite(t.kind, t.team, t.face, fr, carry, pose)
        screen.blit(spr, (x - ax, y - ay))
        if selected:
            u = t.r * Z / 12.0
            pygame.draw.ellipse(screen, (255, 255, 255), (x - 12 * u, y + 5 * u, 24 * u, 9 * u), max(2, int(2 * u)))

    def draw_fx(self, f):
        kind, x1, y1, x2, y2, p, dur = f
        if p < 0:
            return

        def pt(q, h=22):
            return self.tos(x1 + (x2 - x1) * q, y1 + (y2 - y1) * q - math.sin(q * math.pi) * h)
        if kind == "arrow":
            pygame.draw.line(screen, (60, 40, 20), pt(max(0.0, p - 0.12)), pt(p), max(2, int(1.5 * Z)))
        elif kind == "orb":
            a = pt(p, 10)
            pygame.draw.line(screen, (170, 120, 255), pt(max(0.0, p - 0.2), 10), a, max(2, int(2 * Z)))
            pygame.draw.circle(screen, (150, 110, 240), a, max(3, int(5 * Z)))
            pygame.draw.circle(screen, (235, 245, 255), a, max(2, int(2.5 * Z)))
        elif kind == "ball":
            a = pt(p, 40)
            pygame.draw.circle(screen, (30, 30, 34), a, max(3, int(3.5 * Z)))
        elif kind == "plus":
            x, y = self.tos(x1, y1 - p * 22)
            s = max(3, int(4 * Z))
            pygame.draw.line(screen, (70, 220, 110), (x - s, y), (x + s, y), max(2, int(2 * Z)))
            pygame.draw.line(screen, (70, 220, 110), (x, y - s), (x, y + s), max(2, int(2 * Z)))
        elif kind == "boom":
            c = self.tos(x2, y2)
            pygame.draw.circle(screen, (200, 150, 255), c, max(3, int((8 + p * 42) * Z)), max(1, int(2 * Z)))

    def draw_minimap(self):
        r = self.mm_rect
        screen.blit(self.mm_img, r)
        for b in self.buildings:
            c = (80, 130, 255) if b.team == "p" else (255, 70, 70)
            sz = 7 if b.castle else 4
            rc = (r.x + b.x / WORLD * r.w - sz // 2, r.y + b.y / WORLD * r.h - sz // 2, sz, sz)
            pygame.draw.rect(screen, c, rc)
            pygame.draw.rect(screen, (0, 0, 0), rc, 1)
        for t in self.troops:
            c = (120, 170, 255) if t.team == "p" else (255, 90, 90)
            px, py = int(r.x + t.x / WORLD * r.w), int(r.y + t.y / WORLD * r.h)
            if t.ship:
                pygame.draw.rect(screen, c, (px - 1, py - 1, 3, 3))
            else:
                screen.set_at((px, py), c)
        vw, vh = SW / Z / WORLD * r.w, SH / Z / WORLD * r.h
        pygame.draw.rect(screen, (255, 255, 255),
                         (r.x + self.camx / WORLD * r.w, r.y + self.camy / WORLD * r.h, vw, vh), 1)
        pygame.draw.rect(screen, (30, 20, 10), r, 2)

    def draw_hud(self):
        screen.blit(self.hud_bg, (0, 0))
        text("Золото: %d    Дерево: %d    Войско: %d/%d" % (self.gold, self.wood, self.army_count("p"), MAX_ARMY),
             F_HUD, (255, 255, 255), left=(int(10 * U), int(15 * U)))
        items = self.items
        n = len(items)
        if n:
            cols = min(4, n)
            top = SH - self.bar_h()
            bw = SW / cols
            for idx, (title, sub, fn, afford, active) in enumerate(items):
                row, c = divmod(idx, cols)
                col = (150, 115, 40) if active else ((45, 32, 22) if afford else (28, 20, 15))
                bx, by = c * bw, top + 2 * U + row * BTN_H
                pygame.draw.rect(screen, col, (bx + 2 * U, by + 2 * U, bw - 4 * U, BTN_H - 4 * U))
                tc = (255, 255, 255) if afford else (150, 140, 130)
                text(title, F_BTN, tc, center=(bx + bw / 2, by + 18 * U))
                if sub:
                    text(sub, F_SUB, (240, 210, 120) if afford else (140, 120, 80), center=(bx + bw / 2, by + 36 * U))
        if self.msg_t > 0:
            text(self.msg, F_HUD, (255, 255, 255), center=(SW // 2, int(52 * U)))
        if self.state != 0:
            screen.blit(self.ov, (0, 0))
            text("ПОБЕДА! Замок врага пал" if self.state == 1 else "ПОРАЖЕНИЕ. Замок разрушен",
                 F_BIG, (255, 255, 255), center=(SW // 2, SH // 2))
            text("Коснитесь экрана, чтобы начать заново", F_HUD, (255, 255, 255),
                 center=(SW // 2, SH // 2 + int(40 * U)))


# ---------- главный цикл ----------
if __name__ == "__main__":
    game = Game()
    gc.collect()
    gc.freeze()
    gc.set_threshold(30000, 20, 50)
    pressed, moved, down_ui, down_mm = False, False, False, False
    down = last = (0, 0)
    running = True
    EV_BG = getattr(pygame, "APP_WILLENTERBACKGROUND", -1)   # Android: игра свёрнута
    EV_FG = getattr(pygame, "APP_DIDENTERFOREGROUND", -1)    # Android: игра вернулась
    while running:
        dt = min(0.05, clock.tick(60) / 1000.0)
        for e in pygame.event.get():
            if e.type == EV_BG:
                # на Android в фоне рисовать нельзя — ждём возвращения в игру
                pressed = False
                while running:
                    ev = pygame.event.wait()
                    if ev.type == pygame.QUIT:
                        running = False
                    elif ev.type == EV_FG:
                        break
                clock.tick()
                break
            if e.type == pygame.QUIT:
                running = False
            elif e.type == pygame.KEYDOWN and e.key == pygame.K_ESCAPE:
                running = False
            elif e.type == pygame.MOUSEBUTTONDOWN:
                down = last = e.pos
                pressed, moved = True, False
                down_ui = e.pos[1] > SH - game.bar_h()
                down_mm = (not down_ui) and game.state == 0 and game.mm_rect.collidepoint(e.pos)
                if down_mm:
                    game.mm_goto(e.pos)
            elif e.type == pygame.MOUSEMOTION and pressed:
                if down_mm:
                    game.mm_goto(e.pos)
                    moved = True
                elif not down_ui:
                    if not moved and math.hypot(e.pos[0] - down[0], e.pos[1] - down[1]) > 20:
                        moved = True
                    if moved:
                        game.camx -= (e.pos[0] - last[0]) / Z
                        game.camy -= (e.pos[1] - last[1]) / Z
                        game.clamp()
                last = e.pos
            elif e.type == pygame.MOUSEBUTTONUP and pressed:
                pressed = False
                if not moved and not down_mm:
                    game.tap(*e.pos)

        game.update(dt)
        game.draw(fast=pressed and moved)
        pygame.display.flip()

    pygame.quit()
