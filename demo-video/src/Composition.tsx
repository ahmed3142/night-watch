import React from "react";
import {
  AbsoluteFill,
  Composition,
  Easing,
  Img,
  interpolate,
  Series,
  staticFile,
  useCurrentFrame,
} from "remotion";
import { Audio } from "@remotion/media";
import { loadFont as loadGeist } from "@remotion/google-fonts/Geist";
import { loadFont as loadMono } from "@remotion/google-fonts/GeistMono";
import durations from "./durations.json";
import narration from "../narration.json";

const { fontFamily: SANS } = loadGeist("normal", { weights: ["400", "500"], subsets: ["latin"] });
const { fontFamily: MONO } = loadMono("normal", { weights: ["400", "500"], subsets: ["latin"] });

const FPS = 30;
const LEAD = 9; // frames of picture before the voice starts (picture leads audio)
const TAIL = 18; // air after the line
const C = {
  bg: "#111113",
  surface: "#19191b",
  line: "rgba(237,237,237,0.08)",
  text: "#ededed",
  muted: "#85858b",
  dim: "#55555a",
  amber: "#e3a94b",
  red: "#e5484d",
};
const OUT = Easing.bezier(0.16, 1, 0.3, 1);
const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;

type SceneId = keyof typeof durations;
const sceneFrames = (id: SceneId) => Math.ceil(durations[id] * FPS) + LEAD + TAIL;
const ORDER: SceneId[] = ["hook", "problem", "rules", "night", "delivery", "proof", "outro"];
const TOTAL = ORDER.reduce((s, id) => s + sceneFrames(id), 0);
const TEXT: Record<string, string> = Object.fromEntries(narration.map((n) => [n.id, n.text]));

// ------------------------------------------------------------------ helpers
const fadeIn = (f: number, start: number, len = 14) =>
  interpolate(f, [start, start + len], [0, 1], { ...clamp, easing: OUT });
const rise = (f: number, start: number, len = 16) =>
  `0px ${interpolate(f, [start, start + len], [18, 0], { ...clamp, easing: OUT })}px`;

const SceneShell: React.FC<{ id: SceneId; children: React.ReactNode }> = ({ id, children }) => {
  const f = useCurrentFrame();
  const total = sceneFrames(id);
  const opacity = interpolate(f, [0, 10, total - 10, total], [0, 1, 1, 0], clamp);
  return (
    <AbsoluteFill style={{ backgroundColor: C.bg, fontFamily: SANS, color: C.text }}>
      <AbsoluteFill style={{ opacity }}>{children}</AbsoluteFill>
      <Audio src={staticFile(`vo/${id}.mp3`)} from={LEAD} />
      <Captions id={id} />
    </AbsoluteFill>
  );
};

/** Burned-in captions: the narration split into short phrases, timed by length over the voice. */
const Captions: React.FC<{ id: SceneId }> = ({ id }) => {
  const f = useCurrentFrame();
  const phrases = TEXT[id].match(/[^.:,!?]+[.:,!?]*/g)!.map((s) => s.trim()).filter(Boolean);
  const chars = phrases.reduce((s, p) => s + p.length, 0);
  const voice = durations[id] * FPS;
  let t = LEAD;
  let current = "";
  for (const p of phrases) {
    const len = (p.length / chars) * voice;
    if (f >= t && f < t + len) current = p;
    t += len;
  }
  if (!current) return null;
  return (
    <AbsoluteFill style={{ justifyContent: "flex-end", alignItems: "center", paddingBottom: 56 }}>
      <div
        style={{
          maxWidth: 1400,
          padding: "12px 24px",
          borderRadius: 10,
          backgroundColor: "rgba(10,10,11,0.82)",
          fontSize: 38,
          lineHeight: 1.3,
          textAlign: "center",
          color: C.text,
        }}
      >
        {current}
      </div>
    </AbsoluteFill>
  );
};

const Kicker: React.FC<{ children: React.ReactNode; at?: number }> = ({ children, at = 6 }) => {
  const f = useCurrentFrame();
  return (
    <div
      style={{
        fontFamily: MONO,
        fontSize: 26,
        color: C.amber,
        opacity: fadeIn(f, at),
        translate: rise(f, at),
        marginBottom: 20,
      }}
    >
      {children}
    </div>
  );
};

/** A real screenshot with a slow push-in toward a focus point (Ken Burns). */
const Shot: React.FC<{
  src: string;
  dur: number;
  from?: [number, number];
  to?: [number, number];
  zoom?: [number, number];
  width?: number;
}> = ({ src, dur, from = [50, 50], to = [50, 50], zoom = [1, 1.08], width = 1600 }) => {
  const f = useCurrentFrame();
  const p = interpolate(f, [0, dur], [0, 1], { ...clamp, easing: Easing.bezier(0.33, 0, 0.2, 1) });
  return (
    <div
      style={{
        width,
        borderRadius: 16,
        overflow: "hidden",
        border: `1px solid ${C.line}`,
        boxShadow: "0 24px 60px rgba(0,0,0,0.45)",
        opacity: fadeIn(f, 4, 18),
        translate: rise(f, 4, 22),
      }}
    >
      <Img
        src={staticFile(src)}
        style={{
          width: "100%",
          display: "block",
          scale: String(zoom[0] + (zoom[1] - zoom[0]) * p),
          transformOrigin: `${from[0] + (to[0] - from[0]) * p}% ${from[1] + (to[1] - from[1]) * p}%`,
        }}
      />
    </div>
  );
};

const Callout: React.FC<{ at: number; children: React.ReactNode; style?: React.CSSProperties }> = ({
  at,
  children,
  style,
}) => {
  const f = useCurrentFrame();
  return (
    <div
      style={{
        position: "absolute",
        padding: "14px 22px",
        borderRadius: 12,
        backgroundColor: C.surface,
        border: `1px solid ${C.amber}`,
        fontSize: 30,
        opacity: fadeIn(f, at),
        translate: rise(f, at),
        ...style,
      }}
    >
      {children}
    </div>
  );
};

// ------------------------------------------------------------------ scenes
const Hook: React.FC = () => {
  const f = useCurrentFrame();
  const lines = [
    { words: ["Fraud", "rules,", "spoken", "in", "English."], at: 14 },
    { words: ["Rewritten", "mid-night."], at: 95 },
    { words: ["Decisions", "exact", "to", "the", "Taka."], at: 230 },
  ];
  return (
    <AbsoluteFill style={{ justifyContent: "center", paddingLeft: 160 }}>
      {lines.map((l, i) => (
        <div key={i} style={{ fontSize: 96, fontWeight: 500, lineHeight: 1.15, letterSpacing: -1.5 }}>
          {l.words.map((w, j) => (
            <span
              key={j}
              style={{
                display: "inline-block",
                marginRight: 26,
                opacity: fadeIn(f, l.at + j * 5, 12),
                translate: rise(f, l.at + j * 5, 14),
                color: i === 2 && j === 4 ? C.amber : C.text,
              }}
            >
              {w}
            </span>
          ))}
        </div>
      ))}
      <div
        style={{
          marginTop: 56,
          display: "flex",
          alignItems: "center",
          gap: 16,
          fontSize: 40,
          color: C.muted,
          opacity: fadeIn(f, 300),
        }}
      >
        <span style={{ width: 14, height: 14, borderRadius: 7, backgroundColor: C.amber }} />
        Night Watch, a real-time rule engine for Byte City Bank
      </div>
    </AbsoluteFill>
  );
};

const EVENTS = [
  ["LOGIN", ""],
  ["SIM_SWAP", ""],
  ["TRANSFER", "late"],
  ["CARD_TXN", ""],
  ["TRANSFER", "twice"],
  ["LOGIN", "out of order"],
  ["MFS_CASHOUT", ""],
  ["TRANSFER", "never arrives"],
  ["RULES_UPDATE", ""],
  ["CARD_TXN", ""],
];

const Problem: React.FC = () => {
  const f = useCurrentFrame();
  return (
    <AbsoluteFill style={{ padding: "120px 160px" }}>
      <Kicker>What the grader sends</Kicker>
      <div style={{ fontSize: 64, fontWeight: 500, opacity: fadeIn(f, 10), translate: rise(f, 10) }}>
        Whole banking nights, streamed live
      </div>
      <div style={{ display: "flex", flexWrap: "wrap", gap: 18, marginTop: 64, width: 1600 }}>
        {EVENTS.map(([type, tag], i) => {
          const at = 40 + i * 16;
          return (
            <div
              key={i}
              style={{
                display: "flex",
                alignItems: "center",
                gap: 14,
                padding: "16px 22px",
                borderRadius: 12,
                backgroundColor: C.surface,
                border: `1px solid ${tag ? C.amber : C.line}`,
                fontFamily: MONO,
                fontSize: 28,
                opacity: fadeIn(f, at),
                translate: `${interpolate(f, [at, at + 18], [60, 0], { ...clamp, easing: OUT })}px 0px`,
              }}
            >
              <span style={{ color: C.muted }}>seq {i + 2}</span>
              {type}
              {tag && <span style={{ color: C.amber, fontFamily: SANS, fontSize: 24 }}>{tag}</span>}
            </div>
          );
        })}
      </div>
      <div style={{ display: "flex", gap: 120, marginTop: 90 }}>
        {[
          ["8 s", "to answer every event"],
          ["Tk 0", "room for error in any balance"],
        ].map(([big, small], i) => (
          <div key={i} style={{ opacity: fadeIn(f, 300 + i * 40), translate: rise(f, 300 + i * 40) }}>
            <div style={{ fontFamily: MONO, fontSize: 96, color: C.amber }}>{big}</div>
            <div style={{ fontSize: 32, color: C.muted }}>{small}</div>
          </div>
        ))}
      </div>
    </AbsoluteFill>
  );
};

const Rules: React.FC = () => {
  const dur = sceneFrames("rules");
  return (
    <AbsoluteFill style={{ padding: "90px 160px", alignItems: "center" }}>
      <div style={{ alignSelf: "flex-start" }}>
        <Kicker>The language model only translates</Kicker>
      </div>
      <Shot src="shots/rules.png" dur={dur} from={[30, 20]} to={[75, 30]} zoom={[1, 1.12]} />
      <Callout at={150} style={{ right: 140, top: 250 }}>
        GPT-4.1 writes the exact rule tree
      </Callout>
      <Callout at={420} style={{ left: 200, bottom: 190 }}>
        Every node checked against the keyword table
      </Callout>
      <Callout at={540} style={{ right: 200, bottom: 190, borderColor: C.text }}>
        <span style={{ fontFamily: MONO, color: C.amber }}>49 / 49</span> test rules exact, Banglish included
      </Callout>
    </AbsoluteFill>
  );
};

const Night: React.FC = () => {
  const f = useCurrentFrame();
  const dur = sceneFrames("night");
  const half = Math.round(dur * 0.48);
  return (
    <AbsoluteFill style={{ padding: "90px 160px", alignItems: "center" }}>
      <div style={{ alignSelf: "flex-start" }}>
        <Kicker>Plain code runs the bank's pipeline</Kicker>
      </div>
      <div style={{ position: "relative", width: 1600, height: 820 }}>
        <div style={{ position: "absolute", opacity: interpolate(f, [half - 8, half + 8], [1, 0], clamp) }}>
          <Shot src="shots/tape.png" dur={half} from={[40, 40]} to={[55, 60]} zoom={[1, 1.07]} />
        </div>
        <div style={{ position: "absolute", opacity: interpolate(f, [half - 8, half + 8], [0, 1], clamp) }}>
          <Shot src="shots/ledger.png" dur={dur - half} from={[60, 40]} to={[70, 62]} zoom={[1.02, 1.12]} />
        </div>
      </div>
      <Callout at={120} style={{ right: 140, top: 190 }}>
        <span style={{ color: C.amber }}>held</span> and <span style={{ color: C.red }}>declined</span> on the night tape
      </Callout>
      <Callout at={half + 60} style={{ right: 140, top: 190 }}>
        Each row: the rule that fired, the balance after
      </Callout>
    </AbsoluteFill>
  );
};

const Delivery: React.FC = () => {
  const f = useCurrentFrame();
  const arriving = [5, 2, 4, 3, 3, 6];
  const scatter = [
    [0, -160],
    [220, 120],
    [-140, 60],
    [360, -40],
    [80, 200],
    [-260, -120],
  ];
  const labels = [
    ["Reorder", "by seq, one night at a time", 140],
    ["Gap timeout", "a missing event is given up after 1.5 s", 230],
    ["Duplicates", "replayed with the exact first answer", 300],
    ["Late copies", "409 STALE_SEQ", 360],
    ["Deadlines", "propagated; slow model calls hedged", 430],
  ] as const;
  return (
    <AbsoluteFill style={{ padding: "110px 160px" }}>
      <Kicker>One sequencer per night</Kicker>
      <div style={{ display: "flex", gap: 120, marginTop: 40 }}>
        <div style={{ position: "relative", width: 760, height: 560 }}>
          {arriving.map((seq, i) => {
            const settle = interpolate(f, [60 + i * 6, 130 + i * 6], [0, 1], { ...clamp, easing: OUT });
            const sorted = [2, 3, 4, 5, 6].indexOf(seq);
            const dup = i === 4;
            const x0 = 300 + scatter[i][0];
            const y0 = 200 + scatter[i][1];
            const x1 = 20 + sorted * 145;
            const y1 = dup ? 420 : 240;
            return (
              <div
                key={i}
                style={{
                  position: "absolute",
                  left: x0 + (x1 - x0) * settle,
                  top: y0 + (y1 - y0) * settle,
                  width: 128,
                  padding: "18px 0",
                  textAlign: "center",
                  borderRadius: 12,
                  fontFamily: MONO,
                  fontSize: 30,
                  backgroundColor: C.surface,
                  border: `1px solid ${dup ? C.amber : C.line}`,
                  opacity: fadeIn(f, 8 + i * 8) * (dup ? interpolate(f, [300, 330], [1, 0.35], clamp) : 1),
                }}
              >
                {seq}
                {dup && <div style={{ fontFamily: SANS, fontSize: 20, color: C.amber }}>duplicate</div>}
              </div>
            );
          })}
          <div
            style={{
              position: "absolute",
              left: 20,
              top: 200,
              width: 715,
              height: 110,
              borderRadius: 16,
              border: `1px dashed ${C.dim}`,
              opacity: fadeIn(f, 120),
            }}
          />
          <div style={{ position: "absolute", left: 20, top: 330, fontSize: 26, color: C.muted, opacity: fadeIn(f, 130) }}>
            processed strictly in order: 2, 3, 4, 5, 6
          </div>
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 26 }}>
          {labels.map(([title, body, at]) => (
            <div key={title} style={{ opacity: fadeIn(f, at), translate: rise(f, at) }}>
              <div style={{ fontSize: 38, fontWeight: 500 }}>{title}</div>
              <div style={{ fontSize: 28, color: C.muted }}>{body}</div>
            </div>
          ))}
        </div>
      </div>
    </AbsoluteFill>
  );
};

const Proof: React.FC = () => {
  const f = useCurrentFrame();
  const stats = [
    { n: 407, suffix: "", label: "automated tests", at: 20 },
    { n: 27, suffix: "", label: "live nights at once", at: 250 },
    { n: 0, suffix: "", label: "wrong answers", at: 330 },
    { n: 7, suffix: " / 7", label: "practice night, live", at: 440 },
  ];
  return (
    <AbsoluteFill style={{ padding: "120px 160px" }}>
      <Kicker>Proof, not promises</Kicker>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "70px 120px", marginTop: 60 }}>
        {stats.map((s) => {
          const v = Math.round(interpolate(f, [s.at, s.at + 30], [0, s.n], { ...clamp, easing: OUT }));
          return (
            <div key={s.label} style={{ opacity: fadeIn(f, s.at), translate: rise(f, s.at) }}>
              <div style={{ fontFamily: MONO, fontSize: 140, lineHeight: 1, color: s.n === 0 ? C.amber : C.text }}>
                {v}
                {s.suffix}
              </div>
              <div style={{ fontSize: 36, color: C.muted, marginTop: 12 }}>{s.label}</div>
            </div>
          );
        })}
      </div>
      <div style={{ marginTop: 70, fontSize: 30, color: C.muted, opacity: fadeIn(f, 120) }}>
        Property test: shuffled, concurrent, duplicated nights equal in-order nights · Fuzz: never a 5xx
      </div>
    </AbsoluteFill>
  );
};

const Outro: React.FC = () => {
  const f = useCurrentFrame();
  return (
    <AbsoluteFill style={{ justifyContent: "center", alignItems: "center" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 22, opacity: fadeIn(f, 6), translate: rise(f, 6) }}>
        <span style={{ width: 22, height: 22, borderRadius: 11, backgroundColor: C.amber }} />
        <span style={{ fontSize: 110, fontWeight: 500, letterSpacing: -2 }}>Night Watch</span>
      </div>
      <div style={{ fontSize: 46, color: C.muted, marginTop: 24, opacity: fadeIn(f, 24) }}>
        The model translates. Code decides.
      </div>
      <div style={{ fontFamily: MONO, fontSize: 30, color: C.muted, marginTop: 60, opacity: fadeIn(f, 50) }}>
        github.com/ahmed3142/night-watch
      </div>
    </AbsoluteFill>
  );
};

const SCENES: Record<SceneId, React.FC> = {
  hook: Hook,
  problem: Problem,
  rules: Rules,
  night: Night,
  delivery: Delivery,
  proof: Proof,
  outro: Outro,
};

export const NightWatchVideo: React.FC = () => (
  <AbsoluteFill style={{ backgroundColor: C.bg }}>
    <Series>
      {ORDER.map((id) => {
        const Scene = SCENES[id];
        return (
          <Series.Sequence key={id} name={id} durationInFrames={sceneFrames(id)}>
            <SceneShell id={id}>
              <Scene />
            </SceneShell>
          </Series.Sequence>
        );
      })}
    </Series>
  </AbsoluteFill>
);

export const MyComposition = () => (
  <Composition
    id="NightWatch"
    component={NightWatchVideo}
    durationInFrames={TOTAL}
    fps={FPS}
    width={1920}
    height={1080}
  />
);
