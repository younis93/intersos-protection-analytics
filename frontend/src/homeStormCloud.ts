const cloudLayers = [
  [0.02, 0.18, 0.19, 0.25, 0.74],
  [0.13, 0.20, 0.16, 0.28, 0.92],
  [0.24, 0.17, 0.15, 0.23, 0.82],
  [0.34, 0.14, 0.15, 0.20, 0.66],
  [0.52, 0.03, 0.32, 0.18, 0.30],
  [0.78, -0.06, 0.32, 0.18, 0.20],
];

export const lightningInterval = 14;
export const firstLightning = 5;
export const lightningTravel = 0.32;
const lightningAfterglow = 0.56;
const lightningDuration = lightningTravel + lightningAfterglow;
export const edgeImpactDuration = 1.55;

export type LightningEdge = 'left' | 'right' | 'bottom';

type Point = {x: number; y: number};

const boltOffsets = [0, -0.44, 0.24, -0.7, -0.14, 0.51, 0.06, 0.62, -0.18, 0.35, 0];

function traceBolt(ctx: CanvasRenderingContext2D, points: Point[], progress: number) {
  const segments = (points.length - 1) * progress;
  ctx.moveTo(points[0].x, points[0].y);
  for (let index = 1; index <= Math.ceil(segments); index++) {
    const from = points[index - 1], to = points[index];
    const blend = Math.min(1, segments - index + 1);
    ctx.lineTo(from.x + (to.x - from.x) * blend, from.y + (to.y - from.y) * blend);
  }
}

function haze(ctx: CanvasRenderingContext2D, x: number, y: number, rx: number, ry: number, color: string, opacity: number) {
  ctx.save();
  ctx.translate(x, y);
  ctx.scale(rx, ry);
  const gradient = ctx.createRadialGradient(0, 0, 0, 0, 0, 1);
  gradient.addColorStop(0, color + opacity.toFixed(3) + ')');
  gradient.addColorStop(0.5, color + (opacity * 0.55).toFixed(3) + ')');
  gradient.addColorStop(1, color + '0)');
  ctx.fillStyle = gradient;
  ctx.fillRect(-1, -1, 2, 2);
  ctx.restore();
}

export function drawHomeStormCloud(ctx: CanvasRenderingContext2D, width: number, height: number, time: number, dark: boolean, lightning?: {age: number; end: Point; edge?: LightningEdge}) {
  const skyDepth = Math.min(340, height * 0.42);
  const cloudColor = dark ? 'rgba(97,125,165,' : 'rgba(52,78,107,';
  const drift = Math.sin(time / 12) * Math.min(105, Math.max(28, width * 0.07));
  for (const [x, y, rx, ry, opacity] of cloudLayers) {
    const lift = Math.sin(time / 8 + x * 6) * 7;
    haze(ctx, x * width + drift, y * skyDepth + lift, Math.max(125, rx * width), ry * skyDepth * 2, cloudColor, opacity);
  }

  if (!lightning) return;
  const {age, end, edge} = lightning;
  if (edge && age >= lightningTravel) {
    const fade = Math.max(0, (edgeImpactDuration - age) / (edgeImpactDuration - lightningTravel)) ** 2;
    const bottom = edge === 'bottom';
    const along = Math.min(190, Math.max(80, (bottom ? width : height) * 0.2));
    haze(ctx, end.x, end.y, bottom ? along : 54, bottom ? 48 : along, 'rgba(111,186,255,', 0.52 * fade);
    haze(ctx, end.x, end.y, bottom ? along * 0.55 : 21, bottom ? 18 : along * 0.55, 'rgba(221,241,255,', 0.55 * fade);
  }
  if (age >= lightningDuration) return;
  const x = 0.15 * width + drift;
  const y = skyDepth * 0.21;
  const progress = Math.min(1, age / lightningTravel);
  const release = Math.max(0, age - lightningTravel);
  const fade = (1 - Math.max(0, release - 0.10) / (lightningAfterglow - 0.10)) ** 1.55;
  haze(ctx, x, y, Math.max(95, width * 0.18), skyDepth * 0.48, 'rgba(210,233,255,', 0.54 * fade);
  if (!edge && age >= lightningTravel) {
    haze(ctx, end.x, end.y, 83, 55, 'rgba(193,225,255,', 0.58 * fade);
  }

  const spread = Math.min(58, width * 0.12);
  const points = boltOffsets.map((offset, index) => {
    const fraction = index / (boltOffsets.length - 1);
    return {x: x + (end.x - x) * fraction + offset * spread, y: y + (end.y - y) * fraction};
  });
  const fork = points[4];

  ctx.save();
  ctx.globalAlpha = fade * (0.34 + 0.66 * progress);
  ctx.lineJoin = 'round';
  ctx.lineCap = 'round';
  ctx.beginPath();
  traceBolt(ctx, points, progress);
  if (progress > 0.4) {
    traceBolt(ctx, [fork, {x: fork.x - spread * 0.42, y: fork.y + 20},
      {x: fork.x - spread * 0.25, y: fork.y + 37}, {x: fork.x - spread * 0.92, y: fork.y + 64}],
    Math.min(1, (progress - 0.4) / 0.45));
  }
  ctx.strokeStyle = 'rgba(112,178,246,0.55)';
  ctx.shadowColor = '#7cbcff';
  ctx.shadowBlur = 15;
  ctx.lineWidth = 5;
  ctx.stroke();
  ctx.shadowBlur = 0;
  ctx.strokeStyle = '#f1f9ff';
  ctx.lineWidth = 1.6;
  ctx.stroke();
  ctx.restore();
}
