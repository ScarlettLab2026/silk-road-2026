#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
凿空西域 · 张骞 —— 竖版知识科普短视频生成器 v3（扁平卡通版）
规格: 1080×1920 (9:16) @ 30fps, H.264 + AAC
配音: Edge-TTS zh-CN-YunjianNeural（云健·男声解说腔，逐句情感化 rate/pitch）
风格: 明亮扁平卡通（天空渐变 + 太阳云朵沙丘 + 描边徽章路线 + 圆角对话框）
对轨: 逐句生成音频 → 光点进度与句子边界同步（说到哪走到哪）
依赖: Pillow, imageio-ffmpeg, edge-tts
运行: python3 scripts/make-zhangqian-video.py
输出: output/video-zhangqian/zhangqian-zhangkong.mp4
"""
import os
import math
import random
import re
import subprocess
import asyncio

from PIL import Image, ImageDraw, ImageFont

import imageio_ffmpeg
import edge_tts

# ============ 路径 ============
ROOT = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(ROOT)
OUT = os.path.join(PROJ, 'output', 'video-zhangqian')
FRAMES = os.path.join(OUT, 'frames')
AUDIO = os.path.join(OUT, 'audio')
SCENES_DIR = os.path.join(OUT, 'scenes')
for d in (OUT, FRAMES, AUDIO, SCENES_DIR):
    os.makedirs(d, exist_ok=True)

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()

# ============ 规格 ============
W, H = 1080, 1920
FPS = 30
PAD = 64
VOICE = 'zh-CN-YunjianNeural'   # 云健·男声解说腔
LEAD_IN = 0.45
LEAD_OUT = 0.70

# ============ 字体 ============
F_TITLE = '/System/Library/Fonts/STHeiti Medium.ttc'
F_BODY = '/System/Library/Fonts/Hiragino Sans GB.ttc'


def _font(path, size):
    return ImageFont.truetype(path, size, index=0)


# ============ 扁平卡通配色 ============
SKY_TOP = (158, 214, 238)       # 浅蓝天空
SKY_BOTTOM = (255, 246, 229)    # 奶油黄
SUN = (255, 200, 80)            # 太阳黄
SUN_RING = (232, 160, 50)       # 太阳描边
CLOUD = (255, 255, 255)
CLOUD_RING = (210, 226, 235)
SAND = (245, 182, 105)          # 沙漠橙
SAND_DARK = (228, 152, 72)      # 深沙橙
ROUTE = (240, 150, 60)          # 路线橙
ROUTE_DARK = (205, 116, 40)     # 路线描边
ROUTE_DIM = (255, 205, 150)     # 未走浅橙
NODE_FILL = (255, 190, 95)      # 节点橙
NODE_DARK = (205, 116, 40)      # 节点描边
TEXT_DARK = (92, 62, 40)        # 深棕文字
TEXT_MID = (150, 108, 70)       # 中棕
TEXT_LIGHT = (255, 252, 244)    # 米白
GREEN = (122, 172, 92)          # 绿洲绿

# ============ 节点（纵向：上=东，下=西）============
NODES = [
    {'name': '长安', 'label': '公元前138年', 'pos': (560, 460)},
    {'name': '匈奴王庭', 'label': '被俘·扣留十余年', 'pos': (396, 720)},
    {'name': '大宛', 'label': '脱逃·费尔干纳', 'pos': (688, 950)},
    {'name': '康居', 'label': '锡尔河', 'pos': (406, 1180)},
    {'name': '大月氏', 'label': '阿姆河·终点', 'pos': (580, 1400)},
]

CN_NUM = ['零', '壹', '贰', '叁', '肆', '伍', '陆', '柒']


def L(text, to, rate='+0%', pitch='+0Hz'):
    return {'text': text, 'to': to, 'rate': rate, 'pitch': pitch}


# ============ 场景（逐句）============
SCENES = [
    {'kind': 'title', 'title': '凿空西域', 'subtitle': '张骞 · 一个人的十三年',
     'lines': [L('凿空西域，张骞。', 0, '-5%', '-5Hz')]},
    {'kind': 'route', 'title': '奉使西行', 'subtitle': '汉武帝遣使 · 联合大月氏夹击匈奴',
     'path': [0],
     'lines': [
         L('公元前一百三十八年，汉武帝派张骞出使西域，', 0, '+0%', '+0Hz'),
         L('想联合大月氏，一起夹击匈奴。', 0, '-3%', '-8Hz'),
         L('长安城外，一百多人出发了，', 0, '-5%', '+4Hz'),
         L('没有人知道，这一走，就是十三年。', 0, '-8%', '-10Hz'),
     ]},
    {'kind': 'route', 'title': '被匈奴俘虏', 'subtitle': '扣留十余年 · 持汉节不失',
     'path': [0, 1],
     'lines': [
         L('刚出河西走廊，张骞就被匈奴骑兵俘虏了。', 0.30, '+0%', '+0Hz'),
         L('他被扣留了十多年，娶妻生子，', 0.70, '-5%', '+4Hz'),
         L('却始终，握着汉朝的符节，不肯放下。', 1.0, '-3%', '-12Hz'),
     ]},
    {'kind': 'route', 'title': '脱逃西行', 'subtitle': '大宛 → 康居 → 大月氏',
     'path': [1, 2, 3, 4],
     'lines': [
         L('等到匈奴放松看守，张骞找机会逃了出来。', 0.10, '+0%', '+0Hz'),
         L('他没有回头东返，而是继续向西，', 0.25, '-3%', '-10Hz'),
         L('穿过大宛，', 0.37, '+0%', '+0Hz'),
         L('越过康居，', 0.72, '+0%', '+0Hz'),
         L('一路走到了阿姆河边的大月氏。', 1.0, '-5%', '-2Hz'),
     ]},
    {'kind': 'route', 'title': '使命未成', 'subtitle': '安居乐业 · 不愿再战',
     'path': [4],
     'lines': [
         L('可是，大月氏已经在这里安居乐业，', 0, '-5%', '+4Hz'),
         L('不想再和匈奴打仗了。', 0, '+0%', '+0Hz'),
         L('张骞没能结盟，却把整个西域的见闻，记在了心里。', 0, '-3%', '-8Hz'),
     ]},
    {'kind': 'route', 'title': '凿空归来', 'subtitle': '十三年 · 生还仅两人',
     'path': [4, 0],
     'lines': [
         L('公元前一百二十六年，张骞终于回到长安。', 0.30, '+0%', '+0Hz'),
         L('出发时一百多人，活着回来的，只有他和堂邑父两个人。', 0.70, '-8%', '+3Hz'),
         L('十三年，他硬生生，凿开了一条路。', 1.0, '-5%', '-10Hz'),
     ]},
    {'kind': 'title', 'title': '凿空西域', 'subtitle': '丝绸之路 · 自此开端',
     'lines': [
         L('葡萄，苜蓿，核桃，西域的种子跟着他回来了。', 0, '-5%', '+4Hz'),
         L('所谓凿空，就是第一个，硬生生凿开一条路的人。', 0, '-8%', '-10Hz'),
     ]},
]


# ============ 路径几何 ============
def path_length(pts):
    total, segs = 0.0, []
    for i in range(len(pts) - 1):
        x0, y0 = pts[i]
        x1, y1 = pts[i + 1]
        dd = math.hypot(x1 - x0, y1 - y0)
        segs.append((dd, pts[i], pts[i + 1]))
        total += dd
    return total, segs


def node_arc_positions(pts):
    total, segs = path_length(pts)
    pos, acc = [0.0], 0.0
    for dd, _p0, _p1 in segs:
        acc += dd
        pos.append(acc / total if total else 0.0)
    return pos


def draw_dashed_line(d, p0, p1, fill, width=6, dash=16, gap=14):
    x0, y0 = p0
    x1, y1 = p1
    dist = math.hypot(x1 - x0, y1 - y0)
    if dist == 0:
        return
    ux, uy = (x1 - x0) / dist, (y1 - y0) / dist
    s = 0.0
    while s < dist:
        e = min(s + dash, dist)
        d.line([(x0 + ux * s, y0 + uy * s), (x0 + ux * e, y0 + uy * e)],
               fill=fill, width=width)
        s += dash + gap


def draw_centered(d, cx, y, text, fnt, fill, stroke=None, sw=0):
    bb = d.textbbox((0, 0), text, font=fnt)
    tw = bb[2] - bb[0]
    x = cx - tw / 2 - bb[0]
    if stroke:
        d.text((x, y), text, font=fnt, fill=fill, stroke_width=sw, stroke_fill=stroke)
    else:
        d.text((x, y), text, font=fnt, fill=fill)
    return bb[3] - bb[1]


_MEASURE = ImageDraw.Draw(Image.new('RGB', (10, 10)))


def wrap_text(text, fnt, max_w):
    lines, cur = [], ''
    for ch in text:
        if _MEASURE.textbbox((0, 0), cur + ch, font=fnt)[2] > max_w:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


# ============ 卡通元素 ============
def draw_sun(d, cx, cy, r):
    for i in range(8):
        ang = i * math.pi / 4
        x1 = cx + math.cos(ang) * (r + 8)
        y1 = cy + math.sin(ang) * (r + 8)
        x2 = cx + math.cos(ang) * (r + 26)
        y2 = cy + math.sin(ang) * (r + 26)
        d.line([(x1, y1), (x2, y2)], fill=SUN_RING, width=6)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=SUN, outline=SUN_RING, width=4)


def draw_cloud(d, cx, cy, s=1.0):
    d.ellipse([cx - 62 * s, cy - 14 * s, cx + 62 * s, cy + 32 * s],
              fill=CLOUD, outline=CLOUD_RING, width=3)
    d.ellipse([cx - 42 * s, cy - 38 * s, cx + 6 * s, cy + 6 * s],
              fill=CLOUD, outline=CLOUD_RING, width=3)
    d.ellipse([cx - 4 * s, cy - 48 * s, cx + 48 * s, cy - 4 * s],
              fill=CLOUD, outline=CLOUD_RING, width=3)


def make_background():
    bg = Image.new('RGB', (W, H))
    d = ImageDraw.Draw(bg)
    for y in range(H):
        f = y / H
        r = int(SKY_TOP[0] * (1 - f) + SKY_BOTTOM[0] * f)
        g = int(SKY_TOP[1] * (1 - f) + SKY_BOTTOM[1] * f)
        b = int(SKY_TOP[2] * (1 - f) + SKY_BOTTOM[2] * f)
        d.line([(0, y), (W, y)], fill=(r, g, b))
    # 太阳 + 云朵
    draw_sun(d, 130, 130, 44)
    draw_cloud(d, 880, 150, 0.8)
    draw_cloud(d, 960, 240, 0.6)
    # 底部沙丘（圆润波浪）
    d.ellipse([-260, 1740, 520, 1990], fill=SAND_DARK)
    d.ellipse([340, 1780, 900, 2060], fill=SAND)
    d.ellipse([680, 1720, 1380, 2000], fill=SAND_DARK)
    d.ellipse([180, 1860, 760, 2100], fill=SAND)
    return bg


# ============ 时间轴 ============
def compute_timeline(scene):
    durs = scene['_durs']
    starts = [LEAD_IN]
    for i in range(len(durs) - 1):
        starts.append(starts[-1] + durs[i])
    total = LEAD_IN + sum(durs) + LEAD_OUT
    return starts, durs, total


def current_line_index(t, starts, durs):
    for i in range(len(durs)):
        if t < starts[i] + durs[i]:
            return i
    return len(durs) - 1


def route_progress(t, starts, durs, progress):
    for i in range(len(durs)):
        end = starts[i] + durs[i]
        if t < end:
            f = max(0.0, min(1.0, (t - starts[i]) / durs[i])) if durs[i] else 1.0
            return progress[i] + (progress[i + 1] - progress[i]) * f
    return 1.0


# ============ 单帧渲染 ============
def render_frame(scene, t, outpath, background):
    bg = background.copy()
    d = ImageDraw.Draw(bg, 'RGBA')

    starts, durs = scene['_starts'], scene['_durs']
    li = current_line_index(t, starts, durs)

    f_title = _font(F_TITLE, 126)
    f_title_sm = _font(F_TITLE, 62)
    f_chap = _font(F_BODY, 32)
    f_sub = _font(F_BODY, 42)
    f_cap = _font(F_BODY, 44)
    f_node = _font(F_BODY, 46)
    f_lab = _font(F_BODY, 32)

    if scene['kind'] == 'title':
        draw_centered(d, W // 2, 760, scene['title'], f_title, TEXT_DARK,
                      stroke=TEXT_LIGHT, sw=4)
        draw_centered(d, W // 2, 960, scene['subtitle'], f_sub, TEXT_MID)
        draw_caption(d, scene, li, f_cap, y=1520)
        bg.save(outpath)
        return

    # ---- route 场景 ----
    draw_centered(d, W // 2, 96, f'第{CN_NUM[scene["_idx"]]}幕', f_chap, NODE_DARK)
    draw_centered(d, W // 2, 140, scene['title'], f_title_sm, TEXT_DARK,
                  stroke=TEXT_LIGHT, sw=3)
    draw_centered(d, W // 2, 224, scene['subtitle'], f_sub, TEXT_MID)
    d.line([(W // 2 - 80, 296), (W // 2 + 80, 296)], fill=ROUTE, width=4)

    path_idx = scene['path']
    pts = [NODES[i]['pos'] for i in path_idx]
    progress = scene['_progress']
    pr = route_progress(t, starts, durs, progress)

    # 1) 未走虚线（浅橙）
    for i in range(len(pts) - 1):
        draw_dashed_line(d, pts[i], pts[i + 1], ROUTE_DIM, width=7)

    # 2) 已走实线（橙金 + 深橙描边）
    if len(pts) >= 2:
        total, segs = path_length(pts)
        target = pr * total
        done = [pts[0]]
        acc = 0.0
        for dd, _p0, p1 in segs:
            if acc + dd <= target:
                done.append(p1)
            else:
                f = (target - acc) / dd if dd else 0.0
                done.append((_p0[0] + (p1[0] - _p0[0]) * f,
                             _p0[1] + (p1[1] - _p0[1]) * f))
                break
            acc += dd
        if len(done) >= 2:
            d.line(done, fill=ROUTE_DARK, width=16)   # 描边层
            d.line(done, fill=ROUTE, width=10)        # 填充层
        px, py = done[-1]
    else:
        px, py = pts[0]

    # 3) 节点徽章
    arc_pos = node_arc_positions(pts) if len(pts) > 1 else [0.0]
    for k, idx in enumerate(path_idx):
        node = NODES[idx]
        x, y = node['pos']
        reached = pr >= arc_pos[k] if len(path_idx) > 1 else True
        if reached:
            d.ellipse([x - 22, y - 22, x + 22, y + 22],
                      fill=NODE_FILL, outline=NODE_DARK, width=4)
            d.ellipse([x - 9, y - 9, x + 9, y + 9], fill=NODE_DARK)
            name_col = TEXT_DARK
        else:
            d.ellipse([x - 20, y - 20, x + 20, y + 20],
                      outline=(200, 150, 100), width=4)
            name_col = (160, 130, 100)
        draw_centered(d, x, y - 68, node['name'], f_node, name_col,
                      stroke=TEXT_LIGHT, sw=3)
        draw_centered(d, x, y + 36, node['label'], f_lab,
                      TEXT_MID if reached else (170, 140, 105))

    # 4) 光点（卡通圆点 + 描边 + 高光）
    r = 15
    d.ellipse([px - r, py - r, px + r, py + r], fill=ROUTE, outline=TEXT_DARK, width=3)
    d.ellipse([px - 6, py - 7, px + 1, py - 1], fill=(255, 255, 255))

    # 5) 字幕（圆角对话框）
    draw_caption(d, scene, li, f_cap, y=1540)

    # 6) 进度条
    draw_progress(d, t / scene['_total'])

    bg.save(outpath)


def draw_caption(d, scene, li, fnt, y):
    text = scene['lines'][li]['text']
    lines = wrap_text(text, fnt, W - PAD * 2 - 40)
    box_h = 64 + len(lines) * 58
    # 圆角白色对话框 + 深橙描边
    x0, y0 = PAD - 20, y - 14
    x1, y1 = W - PAD + 20, y + box_h
    d.rounded_rectangle([x0, y0, x1, y1], radius=26,
                        fill=(255, 255, 255, 235), outline=ROUTE_DARK, width=4)
    yy = y + 22
    for ln in lines:
        draw_centered(d, W // 2, yy, ln, fnt, TEXT_DARK)
        yy += 58


def draw_progress(d, t):
    x0, x1 = PAD, W - PAD
    y = 1688
    d.line([(x0, y), (x1, y)], fill=(230, 200, 165), width=6)
    if t > 0:
        d.line([(x0, y), (x0 + (x1 - x0) * t, y)], fill=ROUTE, width=6)


# ============ 音频（Edge-TTS 逐句）============
def gen_line_audio(text, rate, pitch, outpath):
    async def _gen():
        tts = edge_tts.Communicate(text, VOICE, rate=rate, pitch=pitch)
        await tts.save(outpath)
    asyncio.run(_gen())


def audio_duration(path):
    r = subprocess.run(['afinfo', path], capture_output=True, text=True)
    m = re.search(r'estimated duration:\s*([\d.]+)', r.stdout)
    return float(m.group(1)) if m else 2.0


# ============ 主流程 ============
def main():
    print('准备背景 ...')
    background = make_background()

    scene_mp4s = []
    for si, scene in enumerate(SCENES):
        scene['_idx'] = si + 1
        n_lines = len(scene['lines'])
        print(f'\n=== 场景 {si} · {scene["title"]} ===')

        line_mp3s, durs = [], []
        for j, ln in enumerate(scene['lines']):
            mp3 = os.path.join(AUDIO, f'scene_{si:02d}_line{j}.mp3')
            gen_line_audio(ln['text'], ln['rate'], ln['pitch'], mp3)
            durs.append(audio_duration(mp3))
            line_mp3s.append(mp3)
        scene['_durs'] = durs

        starts, _d, total = compute_timeline(scene)
        scene['_starts'] = starts
        scene['_total'] = total
        progress = [0.0] + [ln['to'] for ln in scene['lines']]
        progress[-1] = 1.0
        scene['_progress'] = progress
        n_frames = max(1, int(round(total * FPS)))
        print(f'  {n_lines} 句 | 场景 {total:.2f}s ({n_frames}帧)')

        sdir = os.path.join(FRAMES, f'scene_{si:02d}')
        os.makedirs(sdir, exist_ok=True)
        for fi in range(n_frames):
            t = fi / FPS
            render_frame(scene, t, os.path.join(sdir, f'{fi:04d}.png'), background)
        print(f'  渲染 {n_frames} 帧完成')

        mp4 = os.path.join(SCENES_DIR, f'scene_{si:02d}.mp4')
        cmd = [FFMPEG, '-y',
               '-framerate', str(FPS), '-i', os.path.join(sdir, '%04d.png')]
        for m in line_mp3s:
            cmd += ['-i', m]

        if n_lines == 1:
            delay = int(starts[0] * 1000)
            fc = f'[1:a]adelay={delay}|{delay},apad[aout]'
        else:
            parts = []
            for j in range(n_lines):
                delay = int(starts[j] * 1000)
                parts.append(f'[{j + 1}:a]adelay={delay}|{delay}[a{j}]')
            mix_in = ''.join(f'[a{j}]' for j in range(n_lines))
            parts.append(f'{mix_in}amix=inputs={n_lines}:duration=longest:normalize=0,apad[aout]')
            fc = ';'.join(parts)

        cmd += ['-filter_complex', fc,
                '-map', '0:v', '-map', '[aout]',
                '-t', f'{total:.3f}',
                '-c:v', 'libx264', '-preset', 'medium', '-crf', '20',
                '-pix_fmt', 'yuv420p',
                '-c:a', 'aac', '-b:a', '160k', '-ar', '44100',
                mp4]
        subprocess.run(cmd, check=True, capture_output=True)
        scene_mp4s.append(mp4)
        print(f'  合成 {os.path.basename(mp4)}')

    final = os.path.join(OUT, 'zhangqian-zhangkong.mp4')
    # 用 concat filter 重新编码拼接（-c copy 会导致 QuickTime 等播放器音频时间戳错乱而无声）
    inputs = []
    for s in scene_mp4s:
        inputs += ['-i', s]
    n = len(scene_mp4s)
    fc = ''.join(f'[{i}:v][{i}:a]' for i in range(n))
    fc += f'concat=n={n}:v=1:a=1[v][a]'
    cmd = [FFMPEG, '-y'] + inputs + [
        '-filter_complex', fc, '-map', '[v]', '-map', '[a]',
        '-c:v', 'libx264', '-preset', 'fast', '-crf', '22', '-pix_fmt', 'yuv420p',
        '-c:a', 'aac', '-b:a', '160k', '-ar', '44100', '-ac', '2',
        '-movflags', '+faststart', final,
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    print(f'\n✅ 视频生成完成: {final}')
    print(f'   大小: {os.path.getsize(final) / 1024 / 1024:.1f} MB')


if __name__ == '__main__':
    main()
