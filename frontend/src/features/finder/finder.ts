import { useEffect, useRef, useState } from "react";
import { apiRequest } from "@/shared/api/client";

export type Kind = "lost" | "found";
export type SpatialType = "point" | "area" | "route";

export interface Place {
  id: string;
  name: string;
  campus: string;
  aliases: string[];
  x: number;
  y: number;
}

export interface GeoPoint {
  name: string;
  campus: string;
  lng: number;
  lat: number;
  crs: "GCJ-02";
  source: "amap_poi" | "amap_click";
}

export interface Draft {
  title: string;
  category: string;
  color: string;
  brand: string;
  description: string;
  start: string;
  end: string;
  place_ids: string[];
  geo_points?: GeoPoint[];
  spatial_type: SpatialType;
}

export interface Candidate {
  found_id: string;
  draft: Draft;
  image?: string | null;
  score: number;
  coverage?: number;
  claim_status?: "needs_review" | "incorrect";
  evidence: string[];
  conflicts: string[];
  claim_question?: string | null;
  legacy_claimable?: boolean;
}

export interface Task {
  id: string;
  status: "active" | "closed";
  draft: Draft;
  demo: boolean;
  created_at: string;
  candidates: Candidate[];
  match_count: number;
}

export interface Notice {
  id: string;
  task_id: string;
  found_id: string;
  message: string;
  created_at: string;
}

export interface FinderConfig {
  demo_enabled: boolean;
  demo_text?: string;
  vision_enabled: boolean;
  asr_enabled: boolean;
  embeddings_enabled: boolean;
  amap_enabled: boolean;
  amap_js_key?: string;
  map_centres?: Record<string, [number, number]>;
  asr_model?: string;
  vision_model?: string;
  embedding_model?: string;
}

export interface LocationCatalog {
  places: Place[];
  categories?: string[];
  source: string;
}

export interface Extraction {
  draft: Draft;
  transcript: string;
  source: string;
  notes: string[];
  extract_id?: string;
  audio_status?: "success" | "failed" | "disabled" | "not_requested";
  vision_status?: "success" | "fallback" | "disabled" | "not_requested";
}

export const airpodsText =
  "下午我从北图去食堂吃饭，回宿舍时发现白色 AirPods 不见了，带透明保护壳和小挂件。";

export function finder<T>(path: string, body?: object) {
  return apiRequest<T>("/api/finder" + path, body === undefined ? undefined : {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function formatTime(value: string) {
  return value ? value.slice(0, 16).replace("T", " ") : "";
}

export function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : "操作失败，请重试";
}

function toDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(new Error("无法读取文件"));
    reader.readAsDataURL(blob);
  });
}

export async function preparePhoto(file: File) {
  if (!/^image\/(jpeg|png|webp)$/.test(file.type) || file.size > 12 * 1024 * 1024) {
    throw new Error("请选择 12 MB 以内的 JPG、PNG 或 WebP 图片");
  }
  const image = await createImageBitmap(file);
  try {
    const scale = Math.min(1, 1440 / Math.max(image.width, image.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(image.width * scale));
    canvas.height = Math.max(1, Math.round(image.height * scale));
    const context = canvas.getContext("2d");
    if (!context) throw new Error("当前浏览器无法预处理图片");
    context.fillStyle = "#fff";
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL("image/jpeg", 0.84);
  } finally {
    image.close();
  }
}

async function encodeWav(blob: Blob) {
  const context = new AudioContext();
  try {
    const original = await context.decodeAudioData(await blob.arrayBuffer());
    const length = Math.round(original.duration * 16000);
    const offline = new OfflineAudioContext(1, length, 16000);
    const source = offline.createBufferSource();
    source.buffer = original;
    source.connect(offline.destination);
    source.start();
    const sample = (await offline.startRendering()).getChannelData(0);
    const array = new ArrayBuffer(44 + sample.length * 2);
    const wav = new DataView(array);
    function tag(offset: number, value: string) {
      for (let i = 0; i < value.length; i++) wav.setUint8(offset + i, value.charCodeAt(i));
    }
    tag(0, "RIFF");
    wav.setUint32(4, array.byteLength - 8, true);
    tag(8, "WAVEfmt ");
    wav.setUint32(16, 16, true);
    wav.setUint16(20, 1, true);
    wav.setUint16(22, 1, true);
    wav.setUint32(24, 16000, true);
    wav.setUint32(28, 32000, true);
    wav.setUint16(32, 2, true);
    wav.setUint16(34, 16, true);
    tag(36, "data");
    wav.setUint32(40, sample.length * 2, true);
    for (let i = 0; i < sample.length; i++) {
      const amplitude = Math.max(-1, Math.min(1, sample[i]));
      wav.setInt16(44 + i * 2, amplitude * (amplitude < 0 ? 32768 : 32767), true);
    }
    return toDataUrl(new Blob([array], { type: "audio/wav" }));
  } finally {
    void context.close();
  }
}

interface Recognition {
  lang: string;
  onresult: ((event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
  onerror: (() => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}

function recognitionClass() {
  const speech = window as Window & {
    SpeechRecognition?: new () => Recognition;
    webkitSpeechRecognition?: new () => Recognition;
  };
  return speech.SpeechRecognition ?? speech.webkitSpeechRecognition;
}

export function useFinderVoice() {
  const stopRef = useRef<(() => void) | null>(null);
  const disposeRef = useRef<(() => void) | null>(null);
  const mounted = useRef(true);
  const [active, setActive] = useState(false);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      disposeRef.current?.();
    };
  }, []);

  async function begin(cloud: boolean, receive: (value: { text?: string; audio?: string }) => void, fail: (message: string) => void) {
    if (stopRef.current) {
      stopRef.current();
      return;
    }
    const finish = () => {
      stopRef.current = null;
      disposeRef.current = null;
      if (mounted.current) setActive(false);
    };
    setActive(true);
    try {
      if (!cloud) {
        const BrowserRecognition = recognitionClass();
        if (!BrowserRecognition) throw new Error("当前浏览器没有可用的语音识别，请改用文字");
        const recognition = new BrowserRecognition();
        recognition.lang = "zh-CN";
        recognition.onresult = (event) => {
          if (mounted.current) receive({ text: event.results[0]?.[0]?.transcript });
        };
        recognition.onerror = () => {
          if (mounted.current) fail("未能完成浏览器语音识别，请检查麦克风权限和网络，或使用文字");
        };
        recognition.onend = finish;
        disposeRef.current = () => recognition.abort();
        stopRef.current = () => recognition.stop();
        recognition.start();
      } else {
        if (!window.MediaRecorder || !navigator.mediaDevices?.getUserMedia) {
          throw new Error("请在 localhost 或 HTTPS 页面使用麦克风");
        }
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        if (!mounted.current) {
          stream.getTracks().forEach((track) => track.stop());
          return;
        }
        let recorder: MediaRecorder;
        try {
          recorder = new MediaRecorder(stream);
        } catch (error) {
          stream.getTracks().forEach((track) => track.stop());
          throw error;
        }
        const chunks: Blob[] = [];
        const timer = window.setTimeout(() => stopRef.current?.(), 15000);
        function release() {
          window.clearTimeout(timer);
          stream.getTracks().forEach((track) => track.stop());
        }
        recorder.ondataavailable = (event) => chunks.push(event.data);
        recorder.onstop = async () => {
          release();
          try {
            const audio = await encodeWav(new Blob(chunks, { type: recorder.mimeType }));
            if (mounted.current) receive({ audio });
          } catch {
            if (mounted.current) fail("录音无法转码，请重新录音或使用文字");
          } finally {
            finish();
          }
        };
        recorder.onerror = () => {
          release();
          if (mounted.current) fail("录音失败，请重新录音或使用文字");
          finish();
        };
        disposeRef.current = () => {
          recorder.onstop = null;
          if (recorder.state === "recording") recorder.stop();
          release();
        };
        stopRef.current = () => {
          if (recorder.state === "recording") recorder.stop();
        };
        recorder.start();
      }
    } catch (error) {
      disposeRef.current?.();
      finish();
      if (mounted.current) {
        fail(error instanceof DOMException ? "无法开启麦克风，请确认权限或使用文字" : errorMessage(error));
      }
    }
  }

  return { active, begin };
}
