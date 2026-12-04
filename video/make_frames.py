"""Build 1920x1080 frames for the Long Tail Agent demo video."""
from PIL import Image, ImageDraw, ImageFont
from pathlib import Path

W, H = 1920, 1080
BG = (11, 15, 20)
PANEL = (18, 25, 34)
LINE = (36, 48, 65)
TEXT = (232, 238, 244)
MUTED = (147, 165, 184)
ACCENT = (76, 195, 138)
WARN = (229, 161, 61)
BAD = (229, 83, 75)

SANS = "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"
SANSB = "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"
MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"

OUT = Path(__file__).parent / "frames"
OUT.mkdir(exist_ok=True)


def font(path, size):
    return ImageFont.truetype(path, size)


def base():
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, H - 90, W, H], fill=PANEL)
    d.text((60, H - 62), "Data by CoinGecko API  ·  Long Tail Agent", font=font(SANS, 30), fill=MUTED)
    return img, d


def wrap(d, text, fnt, max_w):
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if d.textlength(trial, font=fnt) <= max_w:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def caption(d, text, y=880, size=44):
    fnt = font(SANSB, size)
    lines = wrap(d, text, fnt, W - 240)
    total_h = len(lines) * (size + 14)
    d.rounded_rectangle([60, y - 18, W - 60, y + total_h + 6], radius=16, fill=(8, 12, 17))
    for i, line in enumerate(lines):
        d.text((100, y + i * (size + 14)), line, font=fnt, fill=TEXT)


def save(img, name):
    img.save(OUT / name)
    print(name)


# 1 title
img, d = base()
d.text((160, 300), "Long Tail Agent", font=font(SANSB, 120), fill=TEXT)
d.text((160, 450), "Solana token due diligence, grounded in CoinGecko data", font=font(SANS, 48), fill=ACCENT)
d.text((160, 540), "Every figure cited. Every gap admitted. Nothing invented.", font=font(SANS, 40), fill=MUTED)
save(img, "01-title.png")

# 2 problem
img, d = base()
d.text((160, 180), "The problem", font=font(SANSB, 84), fill=TEXT)
lines = [
    "Solana sees thousands of new tokens. Most screeners either",
    "hallucinate numbers or dump raw charts with no verdict.",
    "",
    "A trader deciding in minutes needs cited facts:",
    "liquidity, holder concentration, security flags,",
    "and an honest explanation of the move.",
]
for i, line in enumerate(lines):
    d.text((160, 320 + i * 62), line, font=font(SANS, 44), fill=MUTED if i < 2 else TEXT)
save(img, "02-problem.png")

# 3 memo screenshot scene
img, d = base()
shot = Image.open(Path(__file__).parent.parent / "screenshots/demo-bonk-live.png")
shot = shot.resize((620, int(620 * shot.height / shot.width)))
img.paste(shot.crop((0, 0, 620, 940)), (120, 40))
d.text((800, 200), "One command,", font=font(SANSB, 72), fill=TEXT)
d.text((800, 290), "one cited memo", font=font(SANSB, 72), fill=TEXT)
body = [
    "python3 agent.py BONK",
    "",
    "Price cross-checked on two endpoints.",
    "Liquidity across every pool. Top holders.",
    "GT score, mint and freeze authority.",
    "Category context with comparables.",
    "Each figure carries a [n] citation",
    "to the endpoint call behind it.",
]
for i, line in enumerate(body):
    fnt = font(MONO, 40) if i == 0 else font(SANS, 40)
    d.text((800, 420 + i * 58), line, font=fnt, fill=ACCENT if i == 0 else MUTED)
save(img, "03-memo.png")

# 4 risk
img, d = base()
d.text((160, 160), "A risk score you can audit", font=font(SANSB, 84), fill=TEXT)
d.text((160, 300), "BONK: 25/100 Moderate", font=font(SANSB, 64), fill=WARN)
d.rounded_rectangle([160, 400, 160 + 1400, 440], radius=20, fill=LINE)
d.rounded_rectangle([160, 400, 160 + 350, 440], radius=20, fill=WARN)
rules = [
    "+15  Top 10 holders 30-50%: they hold 40.68%",
    "+5   GT score 40-60: score 59.8, verified",
    "+5   Honeypot status unknown: reported, not guessed",
    "+0   Mint and freeze authority both renounced",
    "",
    "Every rule prints its evidence and citation.",
    "No black box. A judge can re-derive the score.",
]
for i, line in enumerate(rules):
    d.text((160, 500 + i * 60), line, font=font(SANS, 42), fill=TEXT if i < 4 else MUTED)
save(img, "04-risk.png")


def terminal_frame(name, title, txt_path, caption_text):
    img, d = base()
    d.text((120, 80), title, font=font(SANSB, 64), fill=TEXT)
    d.rounded_rectangle([120, 190, W - 120, 840], radius=18, fill=(6, 9, 13), outline=LINE, width=2)
    text = Path(txt_path).read_text(encoding="utf-8").strip().splitlines()
    fnt = font(MONO, 30)
    y = 225
    for line in text[:16]:
        color = ACCENT if "ALERT" in line or "risk" in line else TEXT
        if "High" in line:
            color = BAD
        d.text((160, y), line[:92], font=fnt, fill=color)
        y += 38
    caption(d, caption_text)
    save(img, name)


terminal_frame("05-watchlist.png", "It monitors on its own",
               Path(__file__).parent / "watchlist.txt",
               "Watchlist mode re-checks your tokens and alerts on risk changes, sharp moves, and new pools.")
terminal_frame("06-trending.png", "It screens what is trending",
               Path(__file__).parent / "trending.txt",
               "Trending screen runs full due diligence on Solana's trending tokens and ranks them by risk.")

# 7 closing
img, d = base()
d.text((160, 260), "Grounded. Cited. Honest about gaps.", font=font(SANSB, 84), fill=TEXT)
lines = [
    "13 CoinGecko endpoints drive every section.",
    "Runs from the README with one command.",
    "Mock mode included, clearly labeled, for offline judging.",
    "",
    "github.com/faaatopoa-byte/long-tail-agent",
]
for i, line in enumerate(lines):
    d.text((160, 420 + i * 64), line, font=font(SANS, 44), fill=MUTED if i < 4 else ACCENT)
save(img, "07-close.png")
print("frames done")
