"""Screen audio on LiveKit with a synthetic browser capture, no system picker."""
import asyncio

import smoke_room as S

S.ROOM = "/rooms/legal"
S.INIT += r"""
navigator.mediaDevices.getDisplayMedia = async (options) => {
  const canvas = document.createElement('canvas');
  canvas.width = 640;
  canvas.height = 360;
  const paint = canvas.getContext('2d');
  let frame = 0;
  const timer = setInterval(() => {
    paint.fillStyle = frame++ % 2 ? '#048' : '#064';
    paint.fillRect(0, 0, canvas.width, canvas.height);
  }, 100);
  const video = canvas.captureStream(10).getVideoTracks()[0];
  const settings = video.getSettings.bind(video);
  video.getSettings = () => ({ ...settings(), displaySurface: window.__displaySurface ?? 'browser' });
  const ctx = new AudioContext();
  const destination = ctx.createMediaStreamDestination();
  const oscillator = ctx.createOscillator();
  oscillator.connect(destination);
  oscillator.start();
  await ctx.resume();
  const audio = destination.stream.getAudioTracks()[0];
  window.__testScreen = {video, audio, options, timer, ctx};
  if (!options.audio) audio.stop();
  return new MediaStream(options.audio ? [video, audio] : [video]);
};
"""

TX = """__pcs.filter(pc => pc.connectionState === 'connected').flatMap(pc =>
  pc.getSenders()).filter(s => s.track?.kind === 'audio' && s.track.enabled && s.track.readyState === 'live').length"""
RX = """[...document.querySelectorAll('audio[data-identity]')].filter(a =>
  !a.muted && a.srcObject?.getAudioTracks().some(t => t.enabled && t.readyState === 'live')).length"""
START = """document.querySelector('button[aria-label="Показать экран"]:not(:disabled)')"""
STOP = """document.querySelector('button[aria-label="Остановить показ"]:not(:disabled)')"""


async def check_tracks(caller, listener, count):
    assert await caller.wait_for(f"({TX}) === {count}"), (await caller.js(TX), await caller.state())
    assert await listener.wait_for(f"({RX}) === {count}"), (await listener.js(RX), await listener.state())


async def select_audio(caller):
    assert await caller.click_btn("Ещё")
    assert await caller.js("""(() => {
      const item = [...document.querySelectorAll('button')]
        .find(b => b.textContent.includes('Звук вкладки при следующем показе'));
      item?.click();
      return !!item;
    })()"""), await caller.state()


async def main():
    caller = S.Client("screen-caller", "root", "root-pass", 9535)
    listener = S.Client("screen-listener", "dave", "dave-pass", 9536)
    try:
        for client in (caller, listener):
            await client.start()
            await client.js("localStorage.setItem('room.micPrefs.v1', JSON.stringify({noiseMode:'standard'}))")
        status = await caller.js("""(async () => {
          const me = await (await fetch('/api/v1/auth/me')).json();
          return (await fetch('/api/v1/admin/settings/screen', {
            method: 'PUT', headers: {'content-type': 'application/json', 'X-CSRF-Token': me.csrf_token},
            body: JSON.stringify({share_audio: true}),
          })).status;
        })()""")
        assert status == 200, status
        for client in (caller, listener):
            assert await client.join(), client.label
        await check_tracks(caller, listener, 1)

        assert await caller.wait_for(f"!!{START}")
        assert await caller.click_btn("Показать экран")
        assert await caller.wait_for("window.__testScreen?.options.audio === false")
        await check_tracks(caller, listener, 1)
        assert await caller.wait_for(f"!!{STOP}")
        assert await caller.click_btn("Остановить показ")
        assert await caller.wait_for(f"__testScreen.video.readyState === 'ended' && !!{START}")
        print("OK   Показ без звука по умолчанию")

        await select_audio(caller)
        assert await caller.click_btn("Показать экран")
        assert await caller.wait_for("__testScreen.options.audio.restrictOwnAudio && __testScreen.options.systemAudio === 'exclude'")
        await check_tracks(caller, listener, 2)
        await caller.js("__testScreen.video.stop(); __testScreen.video.dispatchEvent(new Event('ended'))")
        await check_tracks(caller, listener, 1)
        assert await caller.js("__testScreen.audio.readyState") == "ended"
        print("OK   Звук вкладки добавляется явно и прекращается по окончании видео")

        assert await caller.wait_for(f"!!{START}")
        await select_audio(caller)
        await caller.js("window.__displaySurface = 'monitor'; delete window.__testScreen")
        assert await caller.click_btn("Показать экран")
        assert await caller.wait_for("!!window.__testScreen && __testScreen.options.audio && __testScreen.video.readyState === 'live' && __testScreen.audio.readyState === 'ended'")
        await check_tracks(caller, listener, 1)
        print("OK   Общий звук компьютера отбрасывается, показ видео продолжается")
    finally:
        for client in (caller, listener):
            if hasattr(client, "ws"):
                await client.close()


if __name__ == "__main__":
    asyncio.run(main())
