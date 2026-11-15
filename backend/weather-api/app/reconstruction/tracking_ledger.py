"""Weather video reconstruction: tracking ledger."""
from collections import Counter, deque
import math
import cv2
import numpy as np


def prepare_candidates(detections, width, height, confidence):
    result = []
    for (index, source) in enumerate(detections):
        box = source.get('bbox')
        score = source.get('score')
        if not isinstance(box, (tuple, list)) or len(box) != 4 or (not all(
            (type(v) in (int, float) and math.isfinite(v)
             for v in box))) or (not 0 <= box[0] < box[2] <= width) or (
                 not 0 <= box[1] < box[3] <= height) or (type(score) not in (int, float)) or (
                     not math.isfinite(score)) or (not 0 <= score <= 1):
            raise ValueError('Detector returned an invalid original-image box or confidence')
        candidate = dict(source)
        candidate.update(detection_index=index, tracking_only=score < confidence)
        result.append(candidate)
    return result


def anchor(box):
    return [(box[0] + box[2]) / 2, box[3]]


class TrackLedger:

    def __init__(self, width, height, confidence):
        (self.width, self.height, self.confidence) = (width, height, confidence)
        self.tracks = {}
        self.flags = []
        self.flag_count = 0
        self.observation_count = 0
        self.weak_count = 0
        self.clipped_count = 0
        self.unassigned_strong_count = 0

    def observe(self, tracked, candidates, meta, update_index):
        (records, seen_ids, assigned) = ([], set(), set())
        for item in tracked:
            (ident, candidate_index) = (int(item['track_id']), item['detection_index'])
            if ident in seen_ids or candidate_index in assigned or (
                    not 0 <= candidate_index < len(candidates)):
                raise ValueError('Tracker returned duplicate IDs or invalid detection associations')
            seen_ids.add(ident)
            assigned.add(candidate_index)
            raw = candidates[candidate_index]
            (raw_box, box) = (list(raw['bbox']), list(item['bbox']))
            if not all((math.isfinite(v) for v in box)):
                raise ValueError('Tracker returned non-finite coordinates')
            (point, filtered) = (anchor(raw_box), anchor(box))
            clipped = raw_box[0] <= 1 or raw_box[1] <= 1 or raw_box[2] >= self.width - 1 or (
                raw_box[3] >= self.height - 1)
            weak = bool(raw['tracking_only'])
            track = self.tracks.setdefault(ident, {
                'samples': [],
                'classes': Counter(),
                'trail': deque(maxlen=60)
            })
            previous = track['samples'][-1] if track['samples'] else None
            observation_time = meta['capture_time_seconds']
            if observation_time is None:
                observation_time = meta['video_time_seconds']
            gap = previous is not None and (update_index != previous['update_index'] + 1
                                            or observation_time -
                                            previous['observation_time_seconds'] > 0.25)
            segment = previous['segment'] + int(gap) if previous else 1
            if gap:
                track['trail'].clear()
            if previous:
                distance = math.dist(point, previous['bottom_center_px'])
                if distance > math.hypot(self.width, self.height) * 0.08:
                    self.flag_count += 1
                    if len(self.flags) < 100:
                        self.flags.append({
                            'kind':
                            'large_image_displacement',
                            'track_id':
                            ident,
                            'from_frame':
                            previous['frame_index'],
                            'to_frame':
                            meta['frame_index'],
                            'distance_px':
                            round(distance, 2),
                            'meaning':
                            'manual review candidate; not a proven ID switch'
                        })
            record = {
                'track_id':
                ident,
                'frame_index':
                meta['frame_index'],
                'update_index':
                update_index,
                'video_time_seconds':
                meta['video_time_seconds'],
                'observation_time_seconds':
                observation_time,
                'source_id':
                meta['source_id'],
                'class_name':
                item['class_name'],
                'detected_class_name':
                raw['class_name'],
                'confidence':
                raw['score'],
                'state':
                'observed_weak_association' if weak else 'observed',
                'detector_bbox_xyxy':
                raw_box,
                'tracker_bbox_xyxy':
                box,
                'bottom_center_px': [round(n, 3) for n in point],
                'bottom_center_normalized':
                [round(point[0] / self.width, 6),
                 round(point[1] / self.height, 6)],
                'tracker_bottom_center_px': [round(n, 3) for n in filtered],
                'edge_clipped':
                clipped,
                'segment':
                segment,
                'filter_offset_px':
                round(math.dist(point, filtered), 3)
            }
            track['samples'].append(record)
            track['classes'][raw['class_name']] += 1
            track['trail'].append(filtered)
            records.append(record)
            self.observation_count += 1
            self.weak_count += weak
            self.clipped_count += clipped
        unassigned = [
            c for (index, c) in enumerate(candidates)
            if index not in assigned and (not c['tracking_only'])
        ]
        self.unassigned_strong_count += len(unassigned)
        return (records, unassigned)

    def export(self):
        result = []
        for (ident, track) in sorted(self.tracks.items()):
            points = track['samples']
            result.append({
                'track_id':
                ident,
                'observation_count':
                len(points),
                'first_frame':
                points[0]['frame_index'],
                'last_frame':
                points[-1]['frame_index'],
                'visible_span_seconds':
                round(
                    points[-1]['observation_time_seconds'] - points[0]['observation_time_seconds'],
                    6),
                'segment_count':
                points[-1]['segment'],
                'detected_class_counts':
                dict(track['classes']),
                'samples':
                points
            })
        return result

    def quality(self):
        tracks = self.export()
        return {
            'track_count':
            len(tracks),
            'observation_count':
            self.observation_count,
            'weak_associations':
            self.weak_count,
            'edge_clipped_observations':
            self.clipped_count,
            'short_track_threshold_observations':
            5,
            'short_track_count':
            sum((t['observation_count'] < 5 for t in tracks)),
            'track_reappearance_gaps':
            sum((t['segment_count'] - 1 for t in tracks)),
            'unassigned_strong_detections':
            self.unassigned_strong_count,
            'large_displacement_threshold_image_diagonal_fraction':
            0.08,
            'large_displacement_flag_count':
            self.flag_count,
            'review_candidates':
            self.flags,
            'id_switch_count':
            None,
            'identity_accuracy':
            None,
            'manual_review_required':
            True,
            'limitations': [
                'Track IDs are not a ground-truth physical vehicle count.',
                'Absence can mean occlusion, detection failure, or leaving the image.',
                'Jump flags and short tracks are heuristics, not proven tracking errors.',
                'No camera calibration, world positions, real speed, or simulation is produced.'
            ]
        }


PALETTE = [(230, 210, 40), (90, 230, 100), (210, 130, 240), (230, 160, 80), (100, 210, 240),
           (170, 240, 160)]


def render_frame(frame, records, unassigned, ledger, meta, update_index):
    result = cv2.copyMakeBorder(frame, 0, 64, 0, 0, cv2.BORDER_CONSTANT, value=(25, 33, 45))
    held = meta['repeated'] or meta['padded']
    for candidate in unassigned if not held else []:
        (x1, y1, x2, y2) = map(round, candidate['bbox'])
        cv2.rectangle(result, (x1, y1), (x2, y2), (135, 135, 135), 1)
    for item in records:
        ident = item['track_id']
        color = (40, 170,
                 255) if item['state'] == 'observed_weak_association' else PALETTE[(ident - 1) %
                                                                                   len(PALETTE)]
        (x1, y1, x2, y2) = map(round, item['tracker_bbox_xyxy'])
        cv2.rectangle(result, (x1, y1), (x2, y2), color, 2)
        label = f"#{ident} {item['class_name']} {item['confidence']:.2f}"
        cv2.putText(result, label, (max(0, x1), max(14, y1 - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.43,
                    (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(result, label, (max(0, x1), max(14, y1 - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.43,
                    color, 1, cv2.LINE_AA)
        trail = np.array(ledger.tracks[ident]['trail'], dtype=np.int32)
        if len(trail) > 1:
            cv2.polylines(result, [trail], False, color, 1, cv2.LINE_AA)
        cv2.circle(result, tuple(map(round, item['bottom_center_px'])), 2, (255, 255, 255), -1)
    status = 'PADDED / NOT ANALYZED' if meta[
        'padded'] else 'REPEATED / HOLD' if held else 'INDEPENDENT OBSERVATION'
    if meta.get('timing_basis') == 'video_pts_repetition_unknown':
        status = 'ENCODED FRAME / INDEPENDENCE UNKNOWN'
    elif meta.get('timing_basis') == 'original_video_pts_with_explicit_cfr_frame_holds' and (
            not held):
        status = 'SOURCE FRAME / CAPTURE INDEPENDENCE UNKNOWN'
    capture = meta['capture_time_seconds']
    capture_text = 'unknown' if capture is None else f'{capture:.3f}s'
    lines = [
        f"frame {meta['frame_index']:04d} | video {meta['video_time_seconds']:.3f}s | capture {capture_text} | {status}",
        f'ByteTrack update {update_index} | tracks {len(records)} | orange: weak match | gray: unconfirmed | IMAGE SPACE ONLY'
    ]
    for (row, text) in enumerate(lines):
        cv2.putText(result, text, (10, frame.shape[0] + 23 + row * 25), cv2.FONT_HERSHEY_SIMPLEX,
                    0.48, (235, 235, 235), 1, cv2.LINE_AA)
    return result
