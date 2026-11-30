type ClassworkItem = { id: string; topic?: string | null };
type Assignment = ClassworkItem & { dueDate: string };
type Material = ClassworkItem & { createdAt: string };
type Video = ClassworkItem & { sortOrder: number };

const dayPattern = /^\d{4}-\d{2}-\d{2}$/;
const dateFormatter = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' });

function classworkDate(value: string) {
    // A due date without a time is a calendar date in the student's locale.
    if (dayPattern.test(value)) return new Date(`${value}T00:00:00`);
    // Older API records have UTC timestamps without an offset.
    const timestamp = value.includes('T') && !/(?:Z|[+-]\d{2}:?\d{2})$/i.test(value) ? `${value}Z` : value;
    return new Date(timestamp);
}

function dateOrder(value: string, fallback: number) {
    const time = classworkDate(value).getTime();
    return Number.isFinite(time) ? time : fallback;
}

export function formatClassworkDate(value: string) {
    const date = classworkDate(value);
    return Number.isFinite(date.getTime()) ? dateFormatter.format(date) : '';
}

export function classworkTopic(value?: string | null) {
    const label = value?.trim();
    return label?.toLowerCase() === 'no topic' ? '' : label || '';
}

function uniqueItems<T extends ClassworkItem>(items: readonly T[]) {
    const seen = new Set<string>();
    return items.filter(({ id }) => {
        if (seen.has(id)) return false;
        seen.add(id);
        return true;
    });
}

export function groupClasswork<A extends Assignment, M extends Material, V extends Video>(
    assignments: readonly A[], materials: readonly M[], videos: readonly V[],
) {
    return {
        assignments: uniqueItems(assignments)
            .sort((a, b) => dateOrder(a.dueDate, Infinity) - dateOrder(b.dueDate, Infinity))
            .map((item) => ({ ...item, itemType: 'assignment' as const })),
        materials: uniqueItems(materials)
            .sort((a, b) => dateOrder(b.createdAt, -Infinity) - dateOrder(a.createdAt, -Infinity))
            .map((item) => ({ ...item, itemType: 'material' as const })),
        videos: uniqueItems(videos)
            .sort((a, b) => a.sortOrder - b.sortOrder || Number(a.id) - Number(b.id))
            .map((item) => ({ ...item, itemType: 'video' as const })),
    };
}
