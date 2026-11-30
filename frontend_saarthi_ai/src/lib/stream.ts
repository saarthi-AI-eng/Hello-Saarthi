const streamDateFormatter = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });

export function formatStreamTimestamp(value: string) {
    const iso = /^\d{4}-\d{2}-\d{2}T[\d:.]+$/.test(value) ? `${value}Z` : value;
    const date = new Date(iso);
    return Number.isFinite(date.getTime()) ? { dateTime: date.toISOString(), label: streamDateFormatter.format(date) } : null;
}
