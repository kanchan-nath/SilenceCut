import assert from "node:assert/strict";
import test from "node:test";
import {
  applyCorrectedSrtToCues,
  exportCuesToSrt,
  formatSrtTimestamp,
  parseSrtTimestamp,
  parseSrtToEntries,
} from "./srtUtils.ts";
import type { CaptionCue } from "./types.ts";

const SAMPLE_CUES: CaptionCue[] = [
  {
    index: 0,
    start_ms: 120,
    end_ms: 1350,
    text: "Welcome to Silence Cut",
    words: [
      { text: "Welcome", start_ms: 120, end_ms: 480, confidence: 0.95 },
      { text: "to", start_ms: 480, end_ms: 620, confidence: 0.98 },
      { text: "Silence", start_ms: 620, end_ms: 980, confidence: 0.61 },
      { text: "Cut", start_ms: 980, end_ms: 1350, confidence: 0.64 },
    ],
  },
  {
    index: 1,
    start_ms: 1500,
    end_ms: 2900,
    text: "built for Da Vinci",
    words: [
      { text: "built", start_ms: 1500, end_ms: 1850, confidence: 0.92 },
      { text: "for", start_ms: 1850, end_ms: 2050, confidence: 0.99 },
      { text: "Da", start_ms: 2050, end_ms: 2350, confidence: 0.55 },
      { text: "Vinci", start_ms: 2350, end_ms: 2900, confidence: 0.58 },
    ],
  },
];

test("formatSrtTimestamp and parseSrtTimestamp round-trip accurately", () => {
  assert.equal(formatSrtTimestamp(0), "00:00:00,000");
  assert.equal(formatSrtTimestamp(1350), "00:00:01,350");
  assert.equal(formatSrtTimestamp(3661045), "01:01:01,045");
  assert.equal(parseSrtTimestamp("01:01:01,045"), 3661045);
  // Also accept dot separator produced by some LLMs
  assert.equal(parseSrtTimestamp("00:00:01.350"), 1350);
});

test("exportCuesToSrt produces valid standard SRT", () => {
  const srt = exportCuesToSrt(SAMPLE_CUES);
  assert.match(srt, /^1\n00:00:00,120 --> 00:00:01,350\nWelcome to Silence Cut\n\n2\n00:00:01,500 --> 00:00:02,900\nbuilt for Da Vinci/);
});

test("parseSrtToEntries handles CRLF, BOM, markdown fences, and multi-line cues", () => {
  const raw =
    "\uFEFF```srt\r\n1\r\n00:00:00,120 --> 00:00:01,350\r\nWelcome to\r\nSilenceCut\r\n\r\n2\r\n00:00:01,500 --> 00:00:02,900\r\nbuilt for DaVinci\r\n```";
  const entries = parseSrtToEntries(raw);
  assert.equal(entries.length, 2);
  assert.equal(entries[0].text, "Welcome to SilenceCut");
  assert.equal(entries[0].start_ms, 120);
  assert.equal(entries[0].end_ms, 1350);
  assert.equal(entries[1].text, "built for DaVinci");
});

test("applyCorrectedSrtToCues preserves exact word timestamps when word count matches", () => {
  const correctedSrt = [
    "1",
    "00:00:00,120 --> 00:00:01,350",
    "Welcome to Silencer Cut",
    "",
    "2",
    "00:00:01,500 --> 00:00:02,900",
    "built for DaVinci Resolve",
  ].join("\n");

  const res = applyCorrectedSrtToCues(correctedSrt, SAMPLE_CUES);
  assert.equal(res.cues.length, 2);
  assert.equal(res.matchedCount, 2);
  assert.ok(res.updatedWordCount >= 3);

  // Cue 0 had 4 words -> 4 words: exact original timestamps preserved!
  assert.deepEqual(
    res.cues[0].words.map((w) => [w.text, w.start_ms, w.end_ms]),
    [
      ["Welcome", 120, 480],
      ["to", 480, 620],
      ["Silencer", 620, 980],
      ["Cut", 980, 1350],
    ]
  );
  assert.equal(res.cues[0].words[2].original_text, "Silence");
  assert.equal(res.cues[0].words[2].corrected_by, "user");
  assert.equal(res.cues[0].words[2].confidence, 1.0);
});

test("applyCorrectedSrtToCues smoothly redistributes timings when LLM merges words", () => {
  const correctedSrt = [
    "1",
    "00:00:00,120 --> 00:00:01,350",
    "Welcome to SilenceCut",
    "",
    "2",
    "00:00:01,500 --> 00:00:02,900",
    "built for DaVinci",
  ].join("\n");

  const res = applyCorrectedSrtToCues(correctedSrt, SAMPLE_CUES);
  assert.equal(res.cues.length, 2);
  assert.equal(res.cues[0].words.length, 3);
  assert.equal(res.cues[0].words[0].start_ms, 120);
  assert.equal(res.cues[0].words[2].end_ms, 1350);
  assert.equal(res.cues[0].words[2].text, "SilenceCut");
  assert.equal(res.words.length, 6);
});

test("applyCorrectedSrtToCues works standalone with no existing cues", () => {
  const srt = "1\n00:00:00,500 --> 00:00:02,000\nHello world from cloud\n";
  const res = applyCorrectedSrtToCues(srt, []);
  assert.equal(res.cues.length, 1);
  assert.equal(res.cues[0].words.length, 4);
  assert.equal(res.cues[0].start_ms, 500);
  assert.equal(res.cues[0].end_ms, 2000);
});
