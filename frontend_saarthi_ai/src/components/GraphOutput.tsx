import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from 'recharts';

interface GraphOutputProps {
    data: { freq: number; mag: number }[];
}

export default function GraphOutput({ data }: GraphOutputProps) {
    return (
        <div className="codelab-graph-panel">
            <div className="graph-header">
                <h4>Plot from program output</h4>

            </div>

            <div className="graph-container">
                <ResponsiveContainer width="100%" height="100%" style={{ background: 'transparent' }}>
                    <LineChart data={data} margin={{ top: 20, right: 30, left: 0, bottom: 20 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#374151" />
                        <XAxis
                            dataKey="freq"
                            label={{ value: 'X', position: 'insideBottom', offset: -10, fill: '#9CA3AF' }}
                            stroke="#9CA3AF"
                            tick={{ fill: '#9CA3AF' }}
                        />
                        <YAxis
                            label={{ value: 'Y', angle: -90, position: 'insideLeft', fill: '#9CA3AF' }}
                            stroke="#9CA3AF"
                            tick={{ fill: '#9CA3AF' }}
                        />
                        <Tooltip
                            contentStyle={{ backgroundColor: '#1F2937', borderColor: '#374151', color: '#F3F4F6' }}
                            itemStyle={{ color: '#818CF8' }}
                            formatter={(value) => [`${Number(value).toFixed(2)}`, 'Y']}
                            labelFormatter={(label) => `X: ${label}`}
                        />
                        <Line
                            type="monotone"
                            dataKey="mag"
                            stroke="#818CF8"
                            strokeWidth={3}
                            dot={false}
                            activeDot={{ r: 6 }}
                        />
                    </LineChart>
                </ResponsiveContainer>
            </div>

        </div>
    );
}
