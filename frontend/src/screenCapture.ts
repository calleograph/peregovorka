import { Track, type LocalParticipant, type LocalTrack, type ScreenShareCaptureOptions, type TrackPublishOptions } from "livekit-client";

interface Share {
  owner: LocalParticipant;
  tracks: LocalTrack[];
  published: Set<LocalTrack>;
  video?: LocalTrack;
  onEnded: () => void;
}

/** Own only this capture's tracks. An older publication can finish after the next capture starts. */
export class ScreenCapture {
  private share?: Share;

  get active(): boolean { return !!this.share; }

  owns(track: LocalTrack | undefined): boolean { return !!track && !!this.share?.tracks.includes(track); }

  async start(owner: LocalParticipant, options: ScreenShareCaptureOptions, publish: TrackPublishOptions, desktopSystemAudio: boolean, onEnded?: () => void): Promise<boolean> {
    if (this.share) return false;
    const share: Share = { owner, tracks: [], published: new Set(), onEnded: () => {
      if (this.share !== share) return;
      onEnded?.();
      void this.stop();
    } };
    this.share = share;
    try {
      const tracks = await owner.createScreenTracks(options);
      if (this.share !== share) { tracks.forEach((t) => t.stop()); return false; }
      share.tracks = tracks;
      const video = tracks.find((t) => t.source === Track.Source.ScreenShare);
      if (!video) throw new Error("Не удалось получить видео для показа экрана.");
      share.video = video;
      const allowAudio = !!options.audio && (desktopSystemAudio || video.mediaStreamTrack.getSettings().displaySurface === "browser");
      const audio = allowAudio ? tracks.find((t) => t.source === Track.Source.ScreenShareAudio) : undefined;
      for (const track of tracks) if (track !== video && track !== audio) track.stop();
      share.tracks = audio ? [video, audio] : [video];
      video.mediaStreamTrack.addEventListener("ended", share.onEnded, { once: true });
      if (video.mediaStreamTrack.readyState === "ended") { await this.stop(); return false; }
      // Publish video first. If it ends while the audio publication is in flight, stop the
      // captured sound immediately and remove that exact publication as soon as it resolves.
      for (const t of share.tracks) {
        await owner.publishTrack(t, publish);
        if (this.share !== share) { await owner.unpublishTrack(t); return false; }
        share.published.add(t);
      }
      return true;
    } catch (e) {
      if (this.share !== share) return false;
      await this.stop();
      throw e;
    }
  }

  unpublished(track: LocalTrack | undefined): void {
    const share = this.share;
    if (!share || !track) return;
    share.published.delete(track);
    if (share.video === track) void this.stop();
  }

  async stop(): Promise<void> {
    const share = this.share;
    if (!share) return;
    this.share = undefined;
    share.video?.mediaStreamTrack.removeEventListener("ended", share.onEnded);
    for (const t of share.tracks) t.stop();
    await Promise.allSettled([...share.published].map((t) => share.owner.unpublishTrack(t)));
  }
}
