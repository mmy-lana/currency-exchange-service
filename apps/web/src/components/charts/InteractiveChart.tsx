import React, { useState, useId } from 'react';
import { HistoricalRatePoint } from '@currency-exchange/shared-types';

export interface InteractiveChartProps {
  points: HistoricalRatePoint[];
  height?: number;
  /** Accessible summary prefix, e.g. "USD/EUR exchange rate over 30D". */
  description?: string;
}

export const InteractiveChart: React.FC<InteractiveChartProps> = ({ points, height = 280, description }) => {
  const [activePoint, setActivePoint] = useState<HistoricalRatePoint | null>(null);
  const rawId = useId();
  const filterId = rawId.replace(/:/g, '');

  if (!points || points.length === 0) {
    return (
      <div style={{ height }} className="flex items-center justify-center border border-[var(--color-fintech-border)] rounded-lg">
        <span className="text-sm font-mono text-[var(--color-fintech-text-muted)]">No data points available</span>
      </div>
    );
  }

  const rates = points.map((p) => p.rate);
  const min = Math.min(...rates);
  const max = Math.max(...rates);
  const range = max - min === 0 ? 1 : max - min;
  // Room for the rate labels on the left and the date labels under the plot.
  const padLeft = 46;
  const padRight = 10;
  const padTop = 12;
  const padBottom = 24;
  const viewBoxWidth = 600;
  const viewBoxHeight = height;
  const plotBottom = viewBoxHeight - padBottom;
  const plotLeft = padLeft;
  const plotRight = viewBoxWidth - padRight;
  // Middle tick for the rate axis, between the max and the min.
  const mid = min + range / 2;

  const coordinates = points.map((p, idx) => {
    const x = (idx / Math.max(1, points.length - 1)) * (plotRight - plotLeft) + plotLeft;
    const y = plotBottom - ((p.rate - min) / range) * (plotBottom - padTop);
    return { x, y, point: p };
  });

  const firstDate = points[0].date;
  const lastDate = points[points.length - 1].date;

  const polylinePoints = coordinates.map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(' ');

  // The chart is a pointer/keyboard read-out of the same series; give screen
  // readers the summary instead of an unlabelled graphic.
  const chartSummary = `${description ?? 'Historical exchange rate'} — low ${min.toFixed(4)}, high ${max.toFixed(4)}, latest ${points[points.length - 1].rate.toFixed(4)}`;

  const areaPath = `M ${coordinates[0].x.toFixed(1)},${plotBottom.toFixed(1)} ` +
    coordinates.map((c) => `L ${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(' ') +
    ` L ${coordinates[coordinates.length - 1].x.toFixed(1)},${plotBottom.toFixed(1)} Z`;

  const handleTouchOrMove = (clientX: number, rect: DOMRect) => {
    const relativeX = clientX - rect.left;
    const ratio = Math.max(0, Math.min(1, relativeX / rect.width));
    const targetIdx = Math.round(ratio * (points.length - 1));
    setActivePoint(points[targetIdx]);
  };

  return (
    <div className="flex flex-col gap-2 w-full select-none">
      <div className="flex justify-between items-center min-h-[32px] px-1">
        <div className="flex items-center gap-2 font-mono text-xs">
          <span className="text-[var(--color-fintech-text-muted)]">Selected:</span>
          <span className="text-[var(--color-emerald-accent)] font-semibold">
            {activePoint ? activePoint.rate.toFixed(4) : points[points.length - 1].rate.toFixed(4)}
          </span>
        </div>
        <div className="font-mono text-xs text-[var(--color-fintech-text-secondary)]">
          {activePoint ? activePoint.date : points[points.length - 1].date}
        </div>
      </div>

      <div
        className="relative w-full overflow-hidden touch-pan-y"
        onTouchMove={(e) => {
          const rect = e.currentTarget.getBoundingClientRect();
          handleTouchOrMove(e.touches[0].clientX, rect);
        }}
        // Touch-end intentionally resets to latest point, not the last scrubbed position
        onTouchEnd={() => setActivePoint(null)}
        onMouseMove={(e) => {
          const rect = e.currentTarget.getBoundingClientRect();
          handleTouchOrMove(e.clientX, rect);
        }}
        onMouseLeave={() => setActivePoint(null)}
      >
        <svg
          viewBox={`0 0 ${viewBoxWidth} ${viewBoxHeight}`}
          className="w-full overflow-visible"
          style={{ height: 'auto', maxHeight: height }}
          role="img"
          aria-label={chartSummary}
        >
          <defs>
            <linearGradient id={`gradient-${filterId}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--color-emerald-primary)" stopOpacity="0.28" />
              <stop offset="100%" stopColor="var(--color-emerald-primary)" stopOpacity="0.0" />
            </linearGradient>
          </defs>

          {/* Rate axis: max, midpoint and min of the window, plus a baseline. */}
          <g
            fill="var(--color-fintech-text-secondary)"
            fontFamily="Inter, system-ui, sans-serif"
            fontSize="11"
            aria-hidden="true"
          >
            <text x="0" y={padTop + 4} dominantBaseline="middle">
              {max.toFixed(4)}
            </text>
            <text x="0" y={(padTop + plotBottom) / 2 + 4} dominantBaseline="middle">
              {mid.toFixed(4)}
            </text>
            <text x="0" y={plotBottom + 4} dominantBaseline="middle">
              {min.toFixed(4)}
            </text>
          </g>
          <line
            x1={plotLeft}
            y1={plotBottom}
            x2={plotRight}
            y2={plotBottom}
            stroke="var(--color-fintech-border)"
            strokeWidth="1"
          />
          <line
            x1={plotLeft}
            y1={(padTop + plotBottom) / 2}
            x2={plotRight}
            y2={(padTop + plotBottom) / 2}
            stroke="var(--color-fintech-border)"
            strokeWidth="1"
            strokeDasharray="3 4"
          />

          <path d={areaPath} fill={`url(#gradient-${filterId})`} />

          <polyline
            fill="none"
            stroke="var(--color-emerald-accent)"
            strokeWidth="2.5"
            strokeLinecap="round"
            strokeLinejoin="round"
            points={polylinePoints}
          />

          {activePoint && (
            (() => {
              const activeCoord = coordinates.find((c) => c.point.date === activePoint.date);
              if (!activeCoord) return null;
              return (
                <g>
                  <line
                    x1={activeCoord.x}
                    y1={0}
                    x2={activeCoord.x}
                    y2={viewBoxHeight}
                    stroke="var(--color-fintech-border-bright)"
                    strokeWidth="1.5"
                    strokeDasharray="4 4"
                  />
                  <circle
                    cx={activeCoord.x}
                    cy={activeCoord.y}
                    r="5"
                    fill="var(--color-fintech-base)"
                    stroke="var(--color-emerald-accent)"
                    strokeWidth="2.5"
                  />
                </g>
              );
            })()
          )}
          {/* Date axis: start and end of the selected window. */}
          <g
            fill="var(--color-fintech-text-secondary)"
            fontFamily="Inter, system-ui, sans-serif"
            fontSize="11"
            aria-hidden="true"
          >
            <text x={plotLeft} y={viewBoxHeight - 6}>
              {firstDate}
            </text>
            <text x={plotRight} y={viewBoxHeight - 6} textAnchor="end">
              {lastDate}
            </text>
          </g>
        </svg>
      </div>
    </div>
  );
};
