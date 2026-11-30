import assert from 'node:assert/strict';
import test from 'node:test';
import { classworkTopic, formatClassworkDate, groupClasswork } from '../src/lib/classwork.ts';

test('Classwork uses resource types even when topic labels name another section', () => {
    const assignments = [{ id: '1', dueDate: '2026-12-01', topic: 'Materials' }, { id: '2', dueDate: '2026-11-30', topic: null }];
    const materials = [{ id: '1', createdAt: '2026-11-20T09:12:12', topic: 'Assignments' }, { id: '2', createdAt: '2026-11-21T09:12:12' }];
    const videos = [{ id: '1', sortOrder: 20, topic: 'No topic' }, { id: '2', sortOrder: 10, topic: 'Sampling' }];
    const sections = groupClasswork(assignments, materials, videos);
    assert.deepEqual(sections.assignments.map(({ id, itemType }) => [id, itemType]), [['2', 'assignment'], ['1', 'assignment']]);
    assert.deepEqual(sections.materials.map(({ id, itemType }) => [id, itemType]), [['2', 'material'], ['1', 'material']]);
    assert.deepEqual(sections.videos.map(({ id, itemType }) => [id, itemType]), [['2', 'video'], ['1', 'video']]);
    assert.deepEqual(Object.values(sections).flat().map(({ topic }) => classworkTopic(topic)), ['', 'Materials', '', 'Assignments', 'Sampling', '']);
});

test('duplicate rows in one resource list appear once and equal IDs across types are retained', () => {
    const assignment = { id: '1', dueDate: '' };
    const material = { id: '1', createdAt: '2026-11-20T09:12:12Z' };
    const video = { id: '1', sortOrder: 0 };
    const grouped = groupClasswork([assignment, assignment], [material, material], [video, video]);
    assert.deepEqual(Object.values(grouped).map((section) => section.length), [1, 1, 1]);
});

test('an empty course has no Classwork rows', () => {
    assert.deepEqual(groupClasswork([], [], []), { assignments: [], materials: [], videos: [] });
});

test('Classwork displays local dates and treats a calendar due date as local', () => {
    const formatter = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' });
    assert.equal(formatClassworkDate('2026-11-24'), formatter.format(new Date(2026, 10, 24)));
    assert.equal(formatClassworkDate('2026-11-20T09:12:12'), formatter.format(new Date('2026-11-20T09:12:12Z')));
    assert.equal(formatClassworkDate(''), '');
});
