import React, { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import i18n from '../../i18n';
import type { TableChartData } from '../../types/folia';

/** Fixed, colour-blind-checked order. Colours returned by the model are ignored. */
const SERIES = ['var(--series-1)', 'var(--series-2)', 'var(--series-3)', 'var(--series-4)', 'var(--series-5)', 'var(--series-6)'];

const TICK = { fontSize: 12, fill: 'var(--ink-2)' };
const AXIS = { stroke: 'var(--line-strong)' };

const formatValue = (v: unknown): string =>
  typeof v === 'number' ? v.toLocaleString(i18n.language, { maximumFractionDigits: 4 }) : String(v ?? '');

type Series = TableChartData['series'][number] & { fill: string };

/** Series whose magnitudes differ wildly get their own plot; one shared axis would flatten the small ones. */
function splitByScale(series: Series[], data: TableChartData['data']): Series[][] {
  const peaks = series.map((s) => Math.max(...data.map((row) => Math.abs(Number(row[s.key]) || 0)), 0));
  const positive = peaks.filter((p) => p > 0);
  if (series.length < 2 || !positive.length || Math.max(...positive) / Math.min(...positive) <= 12) return [series];
  return series.map((s) => [s]);
}

const Plot: React.FC<{ chart: TableChartData; series: Series[]; titled: boolean }> = ({ chart, series, titled }) => {
  const { data, x_key: xKey } = chart;
  const isLine = chart.chart_type === 'line';
  const longest = Math.max(...data.map((row) => String(row[xKey] ?? '').length), 0);
  const sideways = !isLine && (longest > 12 || data.length > 7);
  const height = sideways ? Math.max(200, data.length * (16 + series.length * 20) + 50) : 340;
  const tooltip = (
    <Tooltip
      cursor={isLine ? { stroke: 'var(--line-strong)' } : { fill: 'var(--bg-hover)' }}
      formatter={(value: unknown, name: unknown) => [formatValue(value), String(name)]}
      contentStyle={{
        background: 'var(--bg-elevated)',
        border: 0,
        borderRadius: 8,
        boxShadow: 'var(--shadow-float)',
        fontSize: 13,
      }}
      labelStyle={{ color: 'var(--ink)', fontWeight: 600 }}
      itemStyle={{ color: 'var(--ink-2)' }}
    />
  );
  const legend = series.length > 1 && (
    <Legend
      verticalAlign="top"
      align="left"
      iconType="square"
      iconSize={8}
      wrapperStyle={{ paddingBottom: 14 }}
      formatter={(name) => <span className="text-[13px] text-ink-2">{name}</span>}
    />
  );

  return (
    <figure className="min-w-0">
      {titled && <figcaption className="mb-2 text-[13px] font-medium">{series[0].label}</figcaption>}
      <ResponsiveContainer width="100%" height={height}>
        {isLine ? (
          <LineChart data={data} margin={{ top: 4, right: 16, bottom: 4, left: 0 }}>
            <CartesianGrid vertical={false} stroke="var(--line)" />
            <XAxis dataKey={xKey} tick={TICK} axisLine={AXIS} tickLine={false} />
            <YAxis tick={TICK} axisLine={false} tickLine={false} width={48} domain={['auto', 'auto']} />
            {tooltip}
            {legend}
            {series.map((s) => (
              <Line
                key={s.key}
                type="linear"
                dataKey={s.key}
                name={s.label}
                stroke={s.fill}
                strokeWidth={2}
                dot={{ r: 4, fill: s.fill, stroke: 'var(--bg-canvas)', strokeWidth: 2 }}
                activeDot={{ r: 5 }}
                isAnimationActive={false}
              />
            ))}
          </LineChart>
        ) : (
          <BarChart
            data={data}
            layout={sideways ? 'vertical' : 'horizontal'}
            barGap={2}
            margin={{ top: 4, right: 16, bottom: 4, left: 0 }}
          >
            <CartesianGrid vertical={sideways} horizontal={!sideways} stroke="var(--line)" />
            {sideways ? (
              <XAxis type="number" tick={TICK} axisLine={false} tickLine={false} />
            ) : (
              <XAxis dataKey={xKey} tick={TICK} axisLine={AXIS} tickLine={false} interval={0} />
            )}
            {sideways ? (
              <YAxis
                type="category"
                dataKey={xKey}
                tick={TICK}
                axisLine={AXIS}
                tickLine={false}
                interval={0}
                width={Math.min(220, 24 + longest * 6.6)}
              />
            ) : (
              <YAxis tick={TICK} axisLine={false} tickLine={false} width={48} />
            )}
            {tooltip}
            {legend}
            {series.map((s) => (
              <Bar
                key={s.key}
                dataKey={s.key}
                name={s.label}
                fill={s.fill}
                maxBarSize={22}
                radius={sideways ? [0, 4, 4, 0] : [4, 4, 0, 0]}
                isAnimationActive={false}
              />
            ))}
          </BarChart>
        )}
      </ResponsiveContainer>
    </figure>
  );
};

export const ResultChart: React.FC<{ chart: TableChartData }> = ({ chart }) => {
  const { t } = useTranslation();
  const series = useMemo<Series[]>(
    () => chart.series.slice(0, SERIES.length).map((s, i) => ({ ...s, fill: SERIES[i] })),
    [chart]
  );
  const panels = splitByScale(series, chart.data);

  return (
    <div>
      <div className={panels.length > 1 ? 'grid gap-x-10 gap-y-8 @3xl:grid-cols-2' : ''}>
        {panels.map((panel) => (
          <Plot key={panel[0].key} chart={chart} series={panel} titled={panels.length > 1 || series.length === 1} />
        ))}
      </div>
      <div role="region" aria-label={t('studio.chartData')} tabIndex={0} className="mt-8 overflow-x-auto">
        <table className="w-full border-collapse text-[13px] tabular-nums">
          <thead>
            <tr className="border-b border-line-strong">
              <th scope="col" className="py-2 pr-6 text-left font-medium">
                <span className="sr-only">{t('studio.chartItem')}</span>
              </th>
              {series.map((s) => (
                <th key={s.key} scope="col" className="py-2 pl-4 text-right font-medium">
                  {s.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {chart.data.map((row, i) => (
              <tr key={i} className="border-b border-line last:border-0">
                <th scope="row" className="py-2 pr-6 text-left font-normal">{String(row[chart.x_key] ?? '')}</th>
                {series.map((s) => (
                  <td key={s.key} className="py-2 pl-4 text-right text-ink-2">
                    {formatValue(row[s.key])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};
