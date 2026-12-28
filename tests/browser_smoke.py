"""Optional actual Chromium WebCodecs client smoke with synthetic frames/audio.
pip install playwright; python -m playwright install chromium
python tests/browser_smoke.py --channel chrome  # or msedge on Windows
"""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import argparse
import asyncio
import threading

import numpy as np
from encoder import H264Encoder, OpusEncoder
from streaming_server import StreamServer
from tui import DisplayState


async def main(channel, executable=None):
    from playwright.async_api import async_playwright
    state = DisplayState()
    key = threading.Event()
    server = StreamServer(0,key,lambda:None,state)
    await server.start()
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(channel=channel or None,executable_path=executable,headless=True,
                args=["--autoplay-policy=no-user-gesture-required"])
            try:
                page = await browser.new_page()
                await page.goto(f"http://127.0.0.1:{server.port}/pair/{server.token}/auto-hw")
                await page.wait_for_function("typeof VideoDecoder !== 'undefined' && typeof AudioDecoder !== 'undefined'")
                for _ in range(100):
                    if state.client_connected: break
                    await asyncio.sleep(.05)
                assert state.client_connected, "No browser WebSocket (check H.264 WebCodecs support)"
                await page.locator("#stage").click(position={"x":100,"y":100})
                enc = H264Encoder(320,240,30,500,"x264")
                opus = OpusEncoder()
                server.set_audio(True)
                for i in range(80):
                    frame = np.zeros((240,320,4),dtype=np.uint8)
                    frame[:,:,2]=i*3
                    force = key.is_set() or i==0
                    key.clear()
                    for kind,ts,data in enc.encode(frame,force):
                        server.publish(kind,ts,data)
                    for kind,ts,data in opus.encode(np.zeros((960,2),np.float32)):
                        server.publish(kind,ts,data)
                    await asyncio.sleep(.025)
                await page.wait_for_function("""gotKeyframe && (rendererMode === 'native'
                    ? video.videoWidth === 320 && video.videoHeight === 240
                    : canvas.width === 320 && canvas.height === 240)""")
                await page.wait_for_function("audioDecoder && audioDecoder.state==='configured' && nextAudioTime > 0")
                print("PASS client decoded and rendered 320x240 video; Opus decoder configured and audio scheduled")
                await server.stop()
                await page.wait_for_function("sessionEnded")
                print("PASS shutdown recognized by original-compatible browser client")
            finally:
                await browser.close()
    finally:
        await server.stop()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--channel",choices=["chrome","msedge"])
    parser.add_argument("--executable", help="Optional local Chromium executable")
    args=parser.parse_args()
    asyncio.run(main(args.channel,args.executable))
