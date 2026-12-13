type VideoOrigin = 'classwork' | 'syllabus' | 'chat' | 'search' | 'library' | 'stream';

export function isVideoRouteId(value?: string | null): value is string {
    return !!value && /^[1-9]\d{0,9}$/.test(value) && Number(value) <= 2147483647;
}

export function videoPath(courseId: string | number | null | undefined, videoId: string | number, params = new URLSearchParams()) {
    const path = courseId ? `/courses/${courseId}/videos/${videoId}` : `/videos/${videoId}`;
    const query = params.toString();
    return query ? `${path}?${query}` : path;
}

export function videoContext(origin: VideoOrigin, context: { timestamp?: number; courseId?: number; conversation?: string | null;
    answer?: string; query?: string; offset?: number } = {}) {
    const params = new URLSearchParams({ from: origin });
    if (context.timestamp !== undefined) params.set('t', String(context.timestamp));
    if (context.courseId) params.set('course', String(context.courseId));
    if (isVideoRouteId(context.conversation)) params.set('conversation', context.conversation);
    if (isVideoRouteId(context.answer)) params.set('answer', context.answer);
    if (context.query) params.set('q', context.query);
    if (context.offset) params.set('offset', String(context.offset));
    return params;
}

export function legacyVideoDestination(params: URLSearchParams, videoId?: string) {
    const namedVideo = videoId ?? params.get('video') ?? params.get('videoId');
    const course = params.get('course') ?? params.get('courseId');
    if (isVideoRouteId(namedVideo)) {
        const next = new URLSearchParams(params);
        next.delete('video');
        next.delete('videoId');
        return videoPath(isVideoRouteId(course) ? course : null, namedVideo, next);
    }
    return isVideoRouteId(course) ? `/courses/${course}?tab=classwork` : '/courses';
}

export function videoBack(courseId: string | null | undefined, params: URLSearchParams, staff: boolean) {
    const origin = params.get('from');
    if (origin === 'chat') {
        const conversation = params.get('conversation');
        const answer = params.get('answer');
        const query = new URLSearchParams();
        if (isVideoRouteId(conversation)) {
            query.set('conversation', conversation);
            if (isVideoRouteId(answer)) query.set('answer', answer);
        } else if (courseId) query.set('course', courseId);
        return { to: query.size ? `/chat?${query}` : '/chat', label: 'Back to chat' };
    }
    if (origin === 'search') {
        const query = new URLSearchParams();
        const text = params.get('q');
        const offset = params.get('offset');
        if (text) query.set('q', text);
        if (isVideoRouteId(offset)) query.set('offset', offset);
        return { to: query.size ? `/search?${query}` : '/search', label: 'Back to search' };
    }
    if (courseId && origin === 'syllabus') return { to: `/courses/${courseId}?tab=syllabus`, label: 'Back to Syllabus' };
    if (courseId && origin === 'stream') return { to: `/courses/${courseId}`, label: 'Back to Stream' };
    if (staff && (origin === 'library' || !courseId)) return { to: '/videos', label: 'Back to Library' };
    if (courseId) return { to: `/courses/${courseId}?tab=classwork`, label: 'Back to Classwork' };
    return { to: '/courses', label: 'Back to My Courses' };
}
