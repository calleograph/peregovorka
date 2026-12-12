import { useCallback, useEffect, useState } from "react";
import { Room as LkRoom, RoomEvent } from "livekit-client";
import { reportEvent } from "../clientEvents";
import { describeMediaError } from "../mediaErrors";
import type { MicPrefs } from "../micPrefs";
import { NOISE_HINT, NOISE_LABEL, NOISE_MODES } from "../audio/noiseMode";
import MicProbe from "./MicProbe";
import InfoTip from "./InfoTip";

type Kind = "audioinput" | "audiooutput" | "videoinput";
const LABELS: Record<Kind, string> = { audioinput: "Микрофон", audiooutput: "Динамики", videoinput: "Камера" };
const ACTION: Record<Kind, "mic" | "camera" | "device"> = { audioinput: "mic", videoinput: "camera", audiooutput: "device" };

/** Выбор устройств во время встречи: микрофон, динамики (где поддерживается), камера. Ошибка показывается у самого списка. */
export default function DevicePanel({ room, selected, onDevice, prefs, onPrefs, inline = false }: {
  room: LkRoom;
  selected: Partial<Record<MediaDeviceKind, string>>;
  onDevice: (room: LkRoom, kind: MediaDeviceKind, id: string) => Promise<boolean>;
  prefs?: MicPrefs;
  onPrefs?: (p: MicPrefs, changed: string) => void;
  inline?: boolean;
}) {
  const [devices, setDevices] = useState<Record<Kind, MediaDeviceInfo[]>>({ audioinput: [], audiooutput: [], videoinput: [] });
  const [active, setActive] = useState<Partial<Record<Kind, string>>>({});
  const [errs, setErrs] = useState<Partial<Record<Kind, string>>>({});
  const [switching, setSwitching] = useState<Partial<Record<Kind, boolean>>>({});

  const load = useCallback(async () => {
    const kinds: Kind[] = ["audioinput", "audiooutput", "videoinput"];
    const lists = await Promise.all(kinds.map((k) => LkRoom.getLocalDevices(k, false).catch(() => [] as MediaDeviceInfo[])));
    setDevices({ audioinput: lists[0], audiooutput: lists[1], videoinput: lists[2] });
    setActive(Object.fromEntries(kinds.map((k) => [k, room.getActiveDevice(k) ?? selected[k]])) as Partial<Record<Kind, string>>);
  }, [room, selected]);

  useEffect(() => {
    void load();
    const update = (kind: MediaDeviceKind, id: string) => setActive((a) => ({ ...a, [kind]: id }));
    room.on(RoomEvent.ActiveDeviceChanged, update);
    navigator.mediaDevices?.addEventListener?.("devicechange", load);
    return () => {
      room.off(RoomEvent.ActiveDeviceChanged, update);
      navigator.mediaDevices?.removeEventListener?.("devicechange", load);
    };
  }, [load, room]);

  const pick = async (kind: Kind, id: string) => {
    setErrs((e) => ({ ...e, [kind]: undefined }));
    setSwitching((s) => ({ ...s, [kind]: true }));
    try { if (await onDevice(room, kind, id)) setActive((a) => ({ ...a, [kind]: id })); }
    catch (e) {
      const info = describeMediaError(e, ACTION[kind]);
      setErrs((x) => ({ ...x, [kind]: `Не удалось переключить «${LABELS[kind].toLowerCase()}»: ${info.message}` }));
      reportEvent("device_error", { reason: info.reason, detail: `switch ${kind}: ${String((e as Error)?.message ?? e)}` });
    } finally { setSwitching((s) => ({ ...s, [kind]: false })); }
  };

  const kinds = (Object.keys(LABELS) as Kind[]).filter((k) => devices[k].length > 0 && (k !== "audiooutput" || "setSinkId" in HTMLMediaElement.prototype));
  const Wrap = inline ? "div" : "details";
  return (
    <Wrap className="devices">
      {!inline && <summary>Устройства и микрофон</summary>}
      <div className="cols">
        {kinds.map((k) => (
          <label key={k}>{LABELS[k]}
            <select value={active[k] ?? ""} disabled={switching[k]} onChange={(e) => pick(k, e.target.value)}>
              {devices[k].map((d, i) => <option key={d.deviceId || i} value={d.deviceId}>{d.label || `${LABELS[k]} ${i + 1}`}</option>)}
            </select>
            {errs[k] && <span className="field-err" role="alert">{errs[k]}</span>}
          </label>
        ))}
      </div>
      {prefs && onPrefs && (
        <fieldset className="mic-prefs">
          <legend>Микрофон</legend>
          <div className="noise-modes" role="radiogroup" aria-label="Шумоподавление">
            <span className="noise-title">Шумоподавление</span>
            {NOISE_MODES.map((m) => (
              <label key={m} className="check"><input type="radio" name="noise-mode" checked={prefs.noiseMode === m} onChange={() => onPrefs({ ...prefs, noiseMode: m }, `noise_${m}`)} />
                <span className="check-body">{NOISE_LABEL[m]}<InfoTip>{NOISE_HINT[m]}</InfoTip></span></label>
            ))}
          </div>
          <label className="check"><input type="checkbox" checked={prefs.echoCancellation} onChange={(e) => onPrefs({ ...prefs, echoCancellation: e.target.checked }, e.target.checked ? "echo_on" : "echo_off")} />
            <span className="check-body">Эхоподавление<InfoTip>Нужно, если слушаете через колонки. В наушниках можно выключить.</InfoTip></span></label>
          <label className="check"><input type="checkbox" checked={prefs.autoGainControl} onChange={(e) => onPrefs({ ...prefs, autoGainControl: e.target.checked }, e.target.checked ? "agc_on" : "agc_off")} />
            <span className="check-body">Автоусиление<InfoTip>Выравнивает громкость голоса.</InfoTip></span></label>
          <label className="check"><input type="checkbox" checked={prefs.releaseOnMute} onChange={(e) => onPrefs({ ...prefs, releaseOnMute: e.target.checked }, e.target.checked ? "release_on" : "release_off")} />
            <span className="check-body">Освобождать микрофон, когда он выключен<InfoTip>Выключенный микрофон полностью отпускается, и им могут пользоваться другие программы. Включение чуть медленнее; на Bluetooth-гарнитурах звук может на мгновение переключаться. Применяется при следующем входе в комнату.</InfoTip></span></label>
        </fieldset>
      )}
      {prefs && <MicProbe />}
    </Wrap>
  );
}
