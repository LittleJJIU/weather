"""Weather video reconstruction: tracking."""
from app.reconstruction.paths import project_path
from app.reconstruction.paths import OUTPUT_ROOT
from app.reconstruction.paths import PROJECT_ROOT as ROOT, BACKEND_ROOT as BACKEND
from datetime import datetime, timedelta, timezone
import importlib.metadata
import json
import os
from pathlib import Path
import sys
import time
import uuid
import cv2
import numpy as np
from dotenv import dotenv_values
from app.reconstruction.tracking_ledger import TrackLedger, prepare_candidates, render_frame
from app.reconstruction.media import DiagnosticWriter, load_timeline, make_preview, probe_video, sha256
from app.reconstruction.pipeline.locations import stage_output

ALLOWED_ENV = {
    'INFERENCE_MODEL_PATH', 'INFERENCE_CLASSES_PATH', 'INFERENCE_DEVICE', 'INFERENCE_IMAGE_SIZE',
    'INFERENCE_CONF_THRESHOLD', 'INFERENCE_IOU', 'INFERENCE_MAX_DETECTIONS', 'TRACK_HIGH_THRESH',
    'TRACK_LOW_THRESH', 'TRACK_NEW_THRESH', 'TRACK_BUFFER_FRAMES', 'TRACK_MATCH_THRESH'
}


def load_config(device=None, confidence=None):
    source = dotenv_values(BACKEND / '.env')
    settings = {key: os.environ.get(key, source.get(key)) for key in ALLOWED_ENV}

    def value(key, default):
        return settings.get(key) or default

    config = {
        'model_path':
        str(
            project_path(
                value('INFERENCE_MODEL_PATH', 'backend/weather-api/models/2Ddetect/best.pt'))),
        'classes_path':
        str(
            project_path(
                value('INFERENCE_CLASSES_PATH',
                      'backend/weather-api/models/2Ddetect/classes.yaml'))),
        'device':
        device or value('INFERENCE_DEVICE', 'auto'),
        'image_size':
        int(value('INFERENCE_IMAGE_SIZE', 1280)),
        'confidence':
        float(confidence if confidence is not None else value('INFERENCE_CONF_THRESHOLD', 0.25)),
        'iou':
        float(value('INFERENCE_IOU', 0.7)),
        'max_detections':
        int(value('INFERENCE_MAX_DETECTIONS', 300)),
        'tracker': {
            'track_high_thresh': float(value('TRACK_HIGH_THRESH', 0.25)),
            'track_low_thresh': float(value('TRACK_LOW_THRESH', 0.1)),
            'new_track_thresh': float(value('TRACK_NEW_THRESH', 0.25)),
            'track_buffer': int(value('TRACK_BUFFER_FRAMES', 30)),
            'match_thresh': float(value('TRACK_MATCH_THRESH', 0.8))
        }
    }
    if not 0 < config['confidence'] <= 1 or not 0 < config['iou'] <= 1:
        raise ValueError('Detection confidence/IoU must be in (0, 1]')
    if not 32 <= config['image_size'] <= 2048 or not 1 <= config['max_detections'] <= 1000:
        raise ValueError('Invalid inference size or detection count limit')
    tracker = config['tracker']
    if not 0 <= tracker['track_low_thresh'] < tracker['track_high_thresh'] <= 1:
        raise ValueError('Invalid ByteTrack low/high thresholds')
    if not 0 <= tracker['new_track_thresh'] <= 1 or not 0 < tracker['match_thresh'] <= 1 or (
            not 1 <= tracker['track_buffer'] <= 300):
        raise ValueError('Invalid ByteTrack initialization/matching/buffer settings')
    return config


def initialize(config):
    cache = OUTPUT_ROOT / 'cache'
    cache.mkdir(exist_ok=True)
    os.environ['YOLO_CONFIG_DIR'] = str(cache)
    os.environ['YOLO_AUTOINSTALL'] = 'false'
    os.environ['YOLO_OFFLINE'] = 'true'
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    print('stage1 loading existing PyTorch runtime', flush=True)
    import torch
    import yaml
    print('stage1 loading project YOLO and ByteTrack adapters', flush=True)
    from app.core.tracker import ByteTrackTracker
    from app.inference.yolo import YoloProvider
    torch.set_num_threads(min(4, os.cpu_count() or 1))
    torch.manual_seed(0)
    if config['device'] == 'auto':
        config['device'] = '0' if torch.cuda.is_available() else 'cpu'
    (model, classes_path) = (Path(config['model_path']), Path(config['classes_path']))
    if not model.is_file() or not classes_path.is_file():
        raise ValueError(
            'Configured project weights/classes do not exist; no download is attempted')
    catalog = yaml.safe_load(classes_path.read_text(encoding='utf-8'))['names']
    names = set(catalog.values() if isinstance(catalog, dict) else catalog)
    tracker = ByteTrackTracker(**config['tracker'])
    provider = YoloProvider(model, classes_path, config['device'], config['image_size'],
                            config['iou'], config['max_detections'])
    print(f"stage1 loading local weights on device={config['device']}", flush=True)
    provider.load()
    versions = {
        name: importlib.metadata.version(name)
        for name in ('torch', 'torchvision', 'ultralytics', 'lap', 'opencv-python',
                     'imageio-ffmpeg')
    }
    return (provider, tracker, names, versions)


def write_json(path, value):
    with path.open('x', encoding='utf-8') as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)


def report_text(summary):
    (source, coverage, quality) = (summary['source'], summary['coverage'], summary['quality'])
    independent = coverage['independent_updates'] if coverage[
        'independence_verified'] else '未知（仅按编码帧处理）'
    return f"# 第1阶段：视频时序与全车轨迹验证\n\n处理状态：已生成诊断产物；身份连续性与检测完整性等待人工核对。\n\n- 原视频：`{source['video']}`，{source['width']}×{source['height']}，{source['fps']} FPS。\n- 覆盖：{coverage['written_frames']}/{source['frame_count']} 帧，{('完整片段' if coverage['full_clip'] else '仅限时/限帧短测，不能视为完整验证')}。\n- 跟踪更新：{coverage['tracking_updates']}；确认的独立检测更新：{independent}；排除重复帧 {coverage['repeated_frames']}、补帧 {coverage['padded_frames']}。\n- 返回过的 Track ID：{quality['track_count']}；有效关联观测：{quality['observation_count']}；弱匹配：{quality['weak_associations']}。\n- 少于5次观测的短轨：{quality['short_track_count']}；同ID重新出现造成的轨迹分段：{quality['track_reappearance_gaps']}。\n- 疑似大位移：{quality['large_displacement_flag_count']}；触边观测：{quality['edge_clipped_observations']}。\n- 原视频与录像清单 SHA-256 核对：未改变。\n\n`diagnostic.mp4` 保留源画面尺寸并在下方增加64像素说明栏；彩框表示当前观测，橙框表示已有关联的低置信度检测，灰框表示尚未返回确认ID的强检测。白点为检测框底边中心，轨迹线使用跟踪框底边中心；中断处断线。重复帧只保持回看，不再次推进 ByteTrack，也不生成新观测。\n\n`frames.jsonl` 逐帧保存时序、原始检测、已关联观测和缺席ID。`tracks.json` 按ID聚合，分别保留原检测框与ByteTrack滤波框。`summary.json` 保存参数、版本、输入哈希和统计，`preview.jpg` 便于快速检查。\n\n## 人工检查\n\n- [ ] 关注车辆前后是否保持同一个ID，附近车辆是否发生串ID。\n- [ ] 遮挡、触边及重新出现时，框是否仍属于同一车辆。\n- [ ] 远处小车、近处车辆和低分目标是否存在持续漏检。\n- [ ] 时间点与原视频一致；重复帧没有被误当成独立运动观测。\n- [ ] 判断哪些轨迹足够用于下一阶段，记录不可靠的ID及时间段。\n\n本轮ID从片段起点重新建立，不能直接对应业务事件中的原ID。Track ID总数不是物理车辆总数，疑似跳变不是已经确认的ID切换。缺席可能是离开视野、遮挡或漏检。无人工标注真值，不报告跟踪准确率。当前仅为图像坐标验证，未计算米制位置、真实速度或仿真方案效果。\n"


def run(sample_path,
        max_frames=None,
        device=None,
        confidence=None,
        time_limit=180,
        *,
        output_dir=None,
        on_model_ready=None):
    started = time.monotonic()
    sample = json.loads(sample_path.read_text(encoding='utf-8'))
    video = project_path(sample['video'])
    if not video.is_relative_to(ROOT) or not video.is_file() or video.suffix.lower() != '.mp4':
        raise ValueError('Input must be an existing MP4 inside this project')
    info = probe_video(video)
    (timeline, sidecar) = load_timeline(video, info)
    independence_verified = sidecar is not None and json.loads(
        sidecar.read_text(encoding='utf-8')).get('capture_independence_verified', True)
    if not any((not (m['repeated'] or m['padded']) for m in timeline[:max_frames])):
        raise ValueError('Selected scope contains no independent observations')
    (source_hash, sidecar_hash) = (sha256(video), sha256(sidecar) if sidecar else None)
    config = load_config(device, confidence)
    classes = sample['classes']
    run_id = datetime.now(timezone(
        timedelta(hours=8))).strftime('%Y%m%d_%H%M%S') + '_' + uuid.uuid4().hex[:8]
    output = stage_output(output_dir or OUTPUT_ROOT / run_id, ROOT)
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / 'run.json', {
        'status': 'running',
        'stage': 1,
        'video': str(video.relative_to(ROOT))
    })
    (capture, writer) = (None, None)
    try:
        (provider, tracker, catalog, versions) = initialize(config)
        if on_model_ready is not None:
            on_model_ready()
        print('stage1 model and tracker ready', flush=True)
        if not isinstance(classes, list) or not classes or any(
            (name not in catalog for name in classes)):
            raise ValueError("Sample classes do not match the project's model catalog")
        ledger = TrackLedger(info['width'], info['height'], config['confidence'])
        count = min(max_frames, len(timeline)) if max_frames is not None else len(timeline)
        selected = timeline[:count]
        (previews, timings) = ([], [])
        preview_indices = {round(i * (count - 1) / 3) for i in range(4)}
        capture = cv2.VideoCapture(str(video))
        if not capture.isOpened():
            raise ValueError('OpenCV could not open the input video')
        partial = output / 'diagnostic.partial.mp4'
        writer = DiagnosticWriter(partial, (info['width'], info['height'] + 64), info['fps'])
        (updates, repeated, padded) = (0, 0, 0)
        (records, unassigned, last_ids) = ([], [], set())
        with (output / 'frames.jsonl').open('x', encoding='utf-8') as rows:
            for meta in selected:
                if time.monotonic() - started > time_limit:
                    raise TimeoutError(
                        'Experiment time limit exceeded; partial artifacts are not validated')
                (ok, frame) = capture.read()
                if not ok or frame.shape[:2] != (info['height'], info['width']):
                    raise ValueError('Decoded video frames do not match the preflight probe')
                (detections, current_records, absent) = ([], [], [])
                if meta['repeated'] or meta['padded']:
                    repeated += int(meta['repeated'])
                    padded += int(meta['padded'])
                else:
                    then = time.monotonic()
                    prediction = provider.predict(frame,
                                                  min(config['confidence'],
                                                      tracker.low_confidence_threshold),
                                                  classes=classes)
                    timings.append((time.monotonic() - then) * 1000)
                    if (prediction.image_width, prediction.image_height) != (info['width'],
                                                                             info['height']):
                        raise ValueError(
                            'Inference coordinate space does not match the original image')
                    detections = prepare_candidates(prediction.detections, info['width'],
                                                    info['height'], config['confidence'])
                    updates += 1
                    (records, unassigned) = ledger.observe(tracker.update(detections, frame),
                                                           detections, meta, updates)
                    current_records = records
                    current_ids = {r['track_id'] for r in records}
                    absent = sorted(last_ids - current_ids)
                    last_ids = current_ids
                processed = not (meta['repeated'] or meta['padded'])
                json.dump(
                    {
                        **meta, 'processed_for_tracking': processed,
                        'independent_observation': processed if independence_verified else None,
                        'detections': detections,
                        'observations': current_records,
                        'previously_visible_ids_not_returned': absent
                    },
                    rows,
                    ensure_ascii=False,
                    allow_nan=False)
                rows.write('\n')
                rendered = render_frame(frame, records, unassigned, ledger, meta, updates)
                writer.write(rendered)
                if meta['frame_index'] in preview_indices:
                    previews.append(rendered)
                if (meta['frame_index'] + 1) % 50 == 0:
                    print(f"stage1 frames={meta['frame_index'] + 1}/{count} updates={updates}",
                          flush=True)
        if count == len(timeline) and capture.read()[0]:
            raise ValueError('Video contains additional frames absent from the timing probe')
        writer.close()
        writer = None
        capture.release()
        capture = None
        checked = probe_video(partial)
        if checked['frame_count'] != count or abs(checked['fps'] - info['fps']) > 0.001:
            raise ValueError('Diagnostic output frame count/rate does not match the input scope')
        if sha256(video) != source_hash or (sidecar and sha256(sidecar) != sidecar_hash):
            raise ValueError('Original evidence changed during the experiment')
        partial.replace(output / 'diagnostic.mp4')
        make_preview(previews, output / 'preview.jpg')
        summary = {
            'schema_version': 1,
            'stage': 1,
            'status': 'completed',
            'manual_review': 'pending',
            'next_stage_ready': False,
            'elapsed_seconds': round(time.monotonic() - started, 3),
            'source': {
                'video': str(video.relative_to(ROOT)),
                'sha256': source_hash,
                'manifest_sha256': sidecar_hash,
                **{
                    key: info[key]
                    for key in info if key != 'timestamps'
                }, 'timing_basis': selected[0]['timing_basis']
            },
            'coverage': {
                'written_frames': count,
                'full_clip': count == len(timeline),
                'tracking_updates': updates,
                'independence_verified': independence_verified,
                'independent_updates': updates if independence_verified else None,
                'repeated_frames': repeated,
                'padded_frames': padded
            },
            'configuration': {
                **config, 'classes': classes,
                'seed': 0,
                'model_sha256': sha256(Path(config['model_path'])),
                'class_catalog_sha256': sha256(Path(config['classes_path'])),
                'threshold_basis': 'experiment confidence; no business ROI/settings changed'
            },
            'versions': versions,
            'quality': ledger.quality(),
            'inference_ms': {
                'median': round(float(np.median(timings)), 3),
                'p95': round(float(np.percentile(timings, 95)), 3)
            },
            'original_files_unchanged': True
        }
        write_json(
            output / 'tracks.json', {
                'schema_version': 1,
                'coordinate_system': 'original_image_pixels_and_normalized',
                'source_sha256': source_hash,
                'tracks': ledger.export()
            })
        write_json(output / 'summary.json', summary)
        (output / 'report.md').write_text(report_text(summary), encoding='utf-8')
        (output / 'run.json').write_text(json.dumps({
            'status': 'completed',
            'stage': 1,
            'manual_review': 'pending'
        }),
                                         encoding='utf-8')
        print(json.dumps(
            {
                'output': str(output.relative_to(ROOT)),
                'coverage': summary['coverage'],
                'track_count': summary['quality']['track_count'],
                'manual_review': 'pending'
            },
            ensure_ascii=False),
              flush=True)
        return output
    except BaseException as exc:
        (output / 'run.json').write_text(json.dumps({
            'status': 'failed',
            'stage': 1,
            'error_type': type(exc).__name__,
            'partial_artifacts_validated': False
        }),
                                         encoding='utf-8')
        raise
    finally:
        if capture is not None:
            capture.release()
        if writer is not None:
            writer.close()
