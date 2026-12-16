// «Вы говорите, но микрофон выключен». Пока отправка выключена, а устройство открыто (так по умолчанию: «не держать микрофон» выключено),
// страница слушает копию дорожки и подсказывает. Копия анализируется только на этом устройстве и никуда не отправляется.
import { levelFromTimeDomain } from "./prejoin";

export const POLL_MS = 100;
/** Уровень речи у микрофона в шкале levelFromTimeDomain (≈ −28 дБ полной шкалы); фон комнаты и вентилятор заметно ниже. */
export const SPEECH_LEVEL = 0.12;

/** Решение по отсчётам уровня: речь — когда за последние 1,5 с громче порога не меньше 60 % отсчётов (щелчки клавиатуры короче). */
export class SpeechRun {
  private recent: boolean[] = [];
  constructor(private readonly frames = 1500 / POLL_MS, private readonly share = 0.6, private readonly level = SPEECH_LEVEL) {}

  push(value: number): boolean {
    this.recent.push(value >= this.level);
    if (this.recent.length > this.frames) this.recent.shift();
    if (this.recent.length < this.frames || this.recent.filter(Boolean).length < this.frames * this.share) return false;
    this.recent = [];
    return true;
  }
}

/** Слушать копию выключенной дорожки; onSpeech — при каждой фразе. Возвращает «остановить» (копия освобождается). */
export function watchMutedSpeech(source: MediaStreamTrack, onSpeech: () => void): () => void {
  const AC = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!AC || source.readyState !== "live") return () => undefined;
  const copy = source.clone();
  copy.enabled = true;                  // копия наследует «выключено» у исходной дорожки
  let ctx: AudioContext;
  try { ctx = new AC(); } catch { copy.stop(); return () => undefined; }
  void ctx.resume().catch(() => undefined);
  const analyser = ctx.createAnalyser();
  analyser.fftSize = 1024;
  ctx.createMediaStreamSource(new MediaStream([copy])).connect(analyser);
  const data = new Uint8Array(analyser.fftSize);
  const run = new SpeechRun();
  const timer = window.setInterval(() => {
    analyser.getByteTimeDomainData(data);
    if (run.push(levelFromTimeDomain(data))) onSpeech();
  }, POLL_MS);
  return () => { window.clearInterval(timer); copy.stop(); void ctx.close().catch(() => undefined); };
}
