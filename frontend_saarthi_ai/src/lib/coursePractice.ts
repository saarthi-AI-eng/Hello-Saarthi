export function coursePracticePath(courseId: string, quizId?: string) {
    const params = new URLSearchParams({ tab: 'practice' });
    if (quizId) params.set('quiz', quizId);
    return `/courses/${courseId}?${params}`;
}
