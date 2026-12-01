"""A delayed microphone at join must not overlap a manual microphone start."""
import asyncio

import smoke_room as S

S.ROOM = "/rooms/pm"
S.INIT += r"""
const captureMic = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
navigator.mediaDevices.getUserMedia = async (constraints) => {
  const hold = !!(constraints?.audio && window.__holdMic);
  if (hold) window.__holdMic = false;
  const stream = await captureMic(constraints);
  if (hold) await new Promise(resolve => { window.__releaseMic = resolve; });
  return stream;
};
"""

TX = """__pcs.filter(pc => pc.connectionState === 'connected').flatMap(pc =>
  pc.getSenders()).filter(s => s.track?.kind === 'audio' && s.track.enabled && s.track.readyState === 'live').length"""
RX = """[...document.querySelectorAll('audio[data-identity]')].filter(a =>
  !a.muted && a.srcObject?.getAudioTracks().some(t => t.enabled && t.readyState === 'live')).length"""
MIC_OFF = """document.querySelector('button[aria-label="Микрофон выкл."]')"""
MIC_ON = """document.querySelector('button[aria-label="Микрофон"]')"""


async def main():
    caller = S.Client("race-caller", "root", "root-pass", 9533)
    listener = S.Client("race-listener", "dave", "dave-pass", 9534)
    try:
        for client in (caller, listener):
            await client.start()
            await client.js("localStorage.setItem('room.micPrefs.v1', JSON.stringify({noiseMode:'standard'}))")
        assert await listener.join()
        assert await listener.wait_for(f"({TX}) === 1"), await listener.state()
        assert await listener.wait_for(f"!!{MIC_ON}"), await listener.state()
        assert await listener.click_btn("Микрофон")
        assert await listener.wait_for(f"({TX}) === 0")

        await caller.goto(S.ROOM)
        assert await caller.wait_for("!!document.querySelector('.pj-actions .btn.primary:not(:disabled)')")
        await caller.js("window.__holdMic = true; document.querySelector('.pj-actions .btn.primary').click()")
        assert await caller.wait_for(f"!!window.__releaseMic && {MIC_OFF} && !{MIC_OFF}.disabled"), await caller.state()
        assert await caller.click_btn("Микрофон выкл.")
        await asyncio.sleep(.2)
        await caller.js("window.__releaseMic()")
        assert await caller.wait_for(f"({TX}) === 1"), await caller.state()
        assert await listener.wait_for(f"({RX}) === 1"), await listener.state()
        # A second queued publication has time to arrive.
        await asyncio.sleep(2)
        assert await caller.js(TX) == await listener.js(RX) == 1
        print("OK   После пересечения двух запусков остаётся по одной активной дорожке")

        assert await caller.wait_for(f"!!{MIC_ON}"), await caller.state()
        assert await caller.click_btn("Микрофон")
        assert await caller.wait_for(f"({TX}) === 0")
        assert await listener.wait_for(f"({RX}) === 0")
        print("OK   Кнопка выключения останавливает передачу звука")
    finally:
        for client in (caller, listener):
            if hasattr(client, "ws"):
                await client.close()


if __name__ == "__main__":
    asyncio.run(main())
