"""Verify actual capture settings, including while RNNoise is in the sender path."""
import asyncio

import smoke_room as S

S.ROOM = "/rooms/mkt"
S.INIT += r"""
window.micCaptures = [];
const getMic = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
navigator.mediaDevices.getUserMedia = async (constraints) => {
  const stream = await getMic(constraints);
  micCaptures.push(...stream.getAudioTracks());
  return stream;
};
"""
RAW = """micCaptures.filter(t => t.enabled && t.readyState === 'live').at(-1)?.getSettings()"""
ENHANCED = """__pcs.filter(pc => pc.connectionState === 'connected').flatMap(pc => pc.getSenders())
  .some(s => s.track?.enabled && s.track.label.includes('MediaStreamAudioDestinationNode'))"""
CONTROLS = """document.querySelectorAll('.mic-prefs input[type=checkbox]')"""


async def main():
    client = S.Client("mic-processing", "root", "root-pass", 9539)
    try:
        await client.start()
        assert await client.join()
        assert await client.wait_for(ENHANCED), await client.state()
        assert await client.wait_for(f"({RAW})?.echoCancellation === true && ({RAW})?.autoGainControl === true && ({RAW})?.noiseSuppression === false")
        device = (await client.js(RAW))["deviceId"]
        assert await client.click_btn("Выбор микрофона, динамиков и камеры")
        assert await client.wait_for(f"!!{CONTROLS}[1]")
        await client.js(f"{CONTROLS}[0].click()")
        assert await client.wait_for(f"({RAW})?.echoCancellation === false && ({RAW})?.autoGainControl === true")
        await client.js(f"{CONTROLS}[1].click()")
        assert await client.wait_for(f"({RAW})?.echoCancellation === false && ({RAW})?.autoGainControl === false && ({RAW})?.noiseSuppression === false && ({ENHANCED})")
        assert (await client.js(RAW))["deviceId"] == device
        print("OK   Эхоподавление и автоусиление меняются на выбранном источнике при работающем RNNoise")
    finally:
        if hasattr(client, "ws"):
            await client.close()


if __name__ == "__main__":
    asyncio.run(main())
