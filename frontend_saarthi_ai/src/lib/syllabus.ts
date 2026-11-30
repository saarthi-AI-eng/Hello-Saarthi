export const activityLabels = { reading: 'Reading', video: 'Video', quiz: 'Quiz', assignment: 'Assignment' } as const;
export type ActivityKind = keyof typeof activityLabels;

export interface Coverage {
    completed: number;
    required: number;
    percent: number | null;
}

export interface CourseActivity {
    kind: ActivityKind;
    resourceId: number;
    title: string;
    href: string | null;
    external: boolean;
}

export interface SyllabusActivity extends CourseActivity {
    required: boolean;
    complete: boolean;
    completionMethod: 'manual' | 'submission';
}

export interface SyllabusUnit {
    id: number;
    title: string;
    description: string;
    progress: Coverage;
    activities: SyllabusActivity[];
}

export interface SyllabusView {
    version: number;
    units: SyllabusUnit[];
    progress: Coverage;
    nextActivity: (SyllabusActivity & { unitId: number; unitTitle: string }) | null;
}

export interface SyllabusReport {
    enrolled: number;
    required: number;
    fullyComplete: number;
    units: { id: number; title: string; required: number; completedStudents: number }[];
    students: { id: number; name: string; progress: Coverage;
        units: { id: number; title: string; progress: Coverage; remaining: string[] }[] }[];
}

export type UnitDraft = Omit<SyllabusUnit, 'id' | 'progress'> & { id?: number; key: string };

export function activityKey(activity: Pick<CourseActivity, 'kind' | 'resourceId'>) {
    return `${activity.kind}-${activity.resourceId}`;
}

export function syllabusPath(courseId: string) {
    return `/courses/${courseId}?tab=syllabus`;
}
