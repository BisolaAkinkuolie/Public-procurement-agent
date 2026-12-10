"""Record a demo video of the chat page by driving a real browser through a few questions.

Start the chat page first (`procurement-agent serve-api`, or F5 in VS Code), then:

    pip install playwright
    python scripts/record_demo.py                 # uses your installed Google Chrome
    python scripts/record_demo.py --browser msedge

The video is saved to recordings/ as a .webm file. Every answer comes live from the running agent.
"""

from __future__ import annotations

import argparse
import asyncio
import shutil
import sys
import time
from pathlib import Path

import httpx

QUESTIONS = [
    "Which vendors received the most services contract value since 2023?",
    "What share of contract value was awarded non-competitively in 2024, and when does policy allow that?",
    "Give me a profile of Irving Shipbuilding.",
]
OUT_DIR = Path(__file__).resolve().parents[1] / "recordings"


async def record(
    url: str, browser_channel: str | None, questions: list[str], answer_timeout_s: int, headless: bool = False
) -> Path:
    from playwright.async_api import async_playwright

    OUT_DIR.mkdir(exist_ok=True)
    async with async_playwright() as p:
        browser = await p.chromium.launch(channel=browser_channel, headless=headless)
        context = await browser.new_context(
            viewport={"width": 1280, "height": 800},
            record_video_dir=str(OUT_DIR),
            record_video_size={"width": 1280, "height": 800},
        )
        page = await context.new_page()
        await page.goto(url)
        await page.wait_for_timeout(1500)

        for i, question in enumerate(questions, start=1):
            print(f"[{i}/{len(questions)}] {question}")
            box = page.locator("#q")
            await box.click()
            await box.fill("")
            await box.press_sequentially(question, delay=35)
            await page.wait_for_timeout(400)
            await box.press("Enter")
            # Each answered question adds one grounding badge; wait for this one's.
            started = time.monotonic()
            await page.locator(".card .badge").nth(i - 1).wait_for(timeout=answer_timeout_s * 1000)
            print(f"      answered in {time.monotonic() - started:.0f}s")
            # The newest card is at the top: open its tool-call details so viewers see the agent's work.
            await page.locator(".card").first.locator("details summary").click()
            await page.wait_for_timeout(4000)  # time to read

        video = page.video
        await context.close()
        await browser.close()
        src = Path(await video.path())
    dest = OUT_DIR / "demo.webm"
    shutil.move(str(src), dest)
    return dest


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--browser", default="chrome", help="chrome, msedge, or 'bundled' for Playwright's Chromium")
    ap.add_argument("--timeout", type=int, default=180, help="seconds to wait for each answer")
    ap.add_argument("--headless", action="store_true", help="don't show the browser window while recording")
    args = ap.parse_args()

    try:
        httpx.get(f"{args.url}/health", timeout=5).raise_for_status()
    except Exception:
        print(f"The chat page isn't running at {args.url}. Start it first (F5 in VS Code, or `serve-api`).")
        return 1

    channel = None if args.browser == "bundled" else args.browser
    path = asyncio.run(record(args.url, channel, QUESTIONS, args.timeout, args.headless))
    print(f"\nSaved {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
