import { useRef, useState } from 'react';
import { ArrowDown, ArrowUp, Plus, Trash2 } from 'lucide-react';
import ConfirmModal from './ConfirmModal';
import { activityKey, activityLabels, type CourseActivity, type SyllabusActivity, type UnitDraft } from '../lib/syllabus';

interface Props {
    units: UnitDraft[];
    catalog: CourseActivity[];
    saving: boolean;
    onChange: (units: UnitDraft[]) => void;
    onSave: () => void;
    dirty: boolean;
}

type Removal = { unit: UnitDraft; activity?: SyllabusActivity };

function move<T>(items: T[], index: number, offset: number): T[] {
    const next = [...items];
    [next[index], next[index + offset]] = [next[index + offset], next[index]];
    return next;
}

function MoveButtons({ name, index, count, onMove }: { name: string; index: number; count: number; onMove: (offset: number) => void }) {
    return <div className="syllabus-controls">
        <button type="button" className="btn btn-outline syllabus-icon" aria-label={`Move ${name} up`} disabled={index === 0} onClick={() => onMove(-1)}><ArrowUp size={17} /></button>
        <button type="button" className="btn btn-outline syllabus-icon" aria-label={`Move ${name} down`} disabled={index + 1 === count} onClick={() => onMove(1)}><ArrowDown size={17} /></button>
    </div>;
}

function AddActivity({ unitKey, catalog, onAdd }: { unitKey: string; catalog: CourseActivity[]; onAdd: (resource: CourseActivity) => void }) {
    const [choice, setChoice] = useState('');
    const resource = catalog.find((activity) => activityKey(activity) === choice);
    return <div className="syllabus-add">
        <div>
            <label htmlFor={`syllabus-activity-${unitKey}`}>Link a course activity</label>
            <select id={`syllabus-activity-${unitKey}`} className="input" value={resource ? choice : ''} onChange={(event) => setChoice(event.target.value)}>
                <option value="">{catalog.length ? 'Choose an activity' : 'No unlinked activities available'}</option>
                {Object.entries(activityLabels).map(([kind, label]) => {
                    const activities = catalog.filter((item) => item.kind === kind);
                    return activities.length > 0 && <optgroup label={kind === 'quiz' ? 'Quizzes' : `${label}s`} key={kind}>
                        {activities.map((item) => <option key={activityKey(item)} value={activityKey(item)}>{item.title}</option>)}
                    </optgroup>;
                })}
            </select>
        </div>
        <button type="button" className="btn btn-secondary" disabled={!resource} onClick={() => {
            if (resource) onAdd(resource);
            setChoice('');
        }}><Plus size={16} /> Link activity</button>
    </div>;
}

export default function SyllabusEditor({ units, catalog, saving, onChange, onSave, dirty }: Props) {
    const [removal, setRemoval] = useState<Removal | null>(null);
    const [announcement, setAnnouncement] = useState('');
    const editor = useRef<HTMLFormElement>(null);
    const used = new Set(units.flatMap((unit) => unit.activities.map(activityKey)));
    const available = catalog.filter((item) => !used.has(activityKey(item)));

    function updateUnit(key: string, change: Partial<UnitDraft>) {
        onChange(units.map((unit) => unit.key === key ? { ...unit, ...change } : unit));
    }

    function addUnit() {
        const key = crypto.randomUUID();
        onChange([...units, { key, title: '', description: '', activities: [] }]);
        requestAnimationFrame(() => editor.current?.querySelector<HTMLInputElement>(`#syllabus-unit-${key}`)?.focus());
    }

    function remove() {
        if (!removal) return;
        const { unit, activity } = removal;
        if (activity) updateUnit(unit.key, { activities: unit.activities.filter((item) => activityKey(item) !== activityKey(activity)) });
        else onChange(units.filter((item) => item.key !== unit.key));
        setAnnouncement('Removed from the draft. Save syllabus to apply this change.');
        setRemoval(null);
    }

    const removedRequired = removal?.activity ? Number(removal.activity.required) : removal?.unit.activities.filter((item) => item.required).length ?? 0;
    return <form ref={editor} className="syllabus-editor" onSubmit={(event) => { event.preventDefault(); onSave(); }}>
        <fieldset disabled={saving} className="syllabus-fields">
            <div className="syllabus-editor-heading">
                <div>
                    <h3>Organize the learning path</h3>
                    <p>Units and activities appear in the order shown. Each course activity can be linked once.</p>
                </div>
                <button type="button" className="btn btn-secondary" disabled={units.length >= 30} onClick={addUnit}><Plus size={17} /> Add unit</button>
            </div>
            {!units.length && <div className="syllabus-empty"><strong>No units yet</strong><p>Add a unit, then link existing course activities to it.</p></div>}
            <p className="syllabus-announcement" role="status">{announcement}</p>
            {units.map((unit, index) => {
                const name = unit.title.trim() || `Unit ${index + 1}`;
                return <section key={unit.key} className="syllabus-unit syllabus-edit-unit" aria-label={`Edit ${name}`}>
                    <div className="syllabus-unit-top">
                        <h4>Unit {index + 1}</h4>
                        <div className="syllabus-controls">
                            <MoveButtons name={name} index={index} count={units.length} onMove={(offset) => {
                                onChange(move(units, index, offset));
                                setAnnouncement(`${name} moved to position ${index + offset + 1}.`);
                            }} />
                            <button type="button" className="btn btn-outline syllabus-icon syllabus-remove" aria-label={`Remove unit ${name}`} onClick={() => setRemoval({ unit })}><Trash2 size={17} /></button>
                        </div>
                    </div>
                    <div className="syllabus-unit-fields">
                        <label>Unit name<input id={`syllabus-unit-${unit.key}`} className="input" value={unit.title} required maxLength={160} onChange={(event) => updateUnit(unit.key, { title: event.target.value })} /></label>
                        <label>Description <span className="syllabus-muted">(optional)</span><textarea className="input" rows={2} value={unit.description} maxLength={1500} onChange={(event) => updateUnit(unit.key, { description: event.target.value })} /></label>
                    </div>
                    <ol className="syllabus-activities">
                        {unit.activities.map((activity, position) => <li key={activityKey(activity)} className="syllabus-edit-row">
                            <div className="syllabus-activity-name">
                                <span className="syllabus-kind">{activityLabels[activity.kind]}</span>
                                <strong>{activity.title}</strong>
                                {!activity.href && <span className="syllabus-unavailable">Unavailable · Remove this link and add an available activity.</span>}
                            </div>
                            <label className="syllabus-required"><input type="checkbox" aria-label={`${activity.title} required`} checked={activity.required} onChange={(event) => updateUnit(unit.key, {
                                activities: unit.activities.map((item) => activityKey(item) === activityKey(activity) ? { ...item, required: event.target.checked } : item),
                            })} /> Required</label>
                            <div className="syllabus-controls">
                                <MoveButtons name={activity.title} index={position} count={unit.activities.length} onMove={(offset) => {
                                    updateUnit(unit.key, { activities: move(unit.activities, position, offset) });
                                    setAnnouncement(`${activity.title} moved to position ${position + offset + 1} in ${name}.`);
                                }} />
                                <button type="button" className="btn btn-outline syllabus-icon syllabus-remove" aria-label={`Remove ${activity.title}`} onClick={() => setRemoval({ unit, activity })}><Trash2 size={17} /></button>
                            </div>
                        </li>)}
                    </ol>
                    <AddActivity unitKey={unit.key} catalog={used.size < 200 ? available : []} onAdd={(resource) => updateUnit(unit.key, {
                        activities: [...unit.activities, { ...resource, required: true, complete: false,
                            completionMethod: resource.kind === 'reading' || resource.kind === 'video' ? 'manual' : 'submission' }],
                    })} />
                </section>;
            })}
        </fieldset>
        <div className="syllabus-save">
            <span>{saving ? 'Saving changes…' : dirty ? 'Unsaved changes' : 'All changes saved'}</span>
            <button type="submit" className="btn btn-primary" disabled={saving || !dirty}>Save syllabus</button>
        </div>
        {removal && <ConfirmModal open title={removal.activity ? 'Remove activity link?' : 'Remove unit?'}
            message={`${removal.activity ? `Remove “${removal.activity.title}” from this syllabus.` : `Remove “${removal.unit.title || 'Untitled unit'}” and its ${removal.unit.activities.length} activity links from this syllabus.`}${removedRequired ? ` This removes ${removedRequired} required ${removedRequired === 1 ? 'activity' : 'activities'} from the progress totals when you save.` : ' This change takes effect when you save.'}`}
            confirmLabel="Remove from draft" onConfirm={remove} onCancel={() => setRemoval(null)} />}
    </form>;
}
