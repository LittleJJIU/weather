"""Short, synthetic connectivity check. No business DB, prompts or keys printed."""
import argparse
import json
import sys
import time
from dataclasses import replace

from app.agent.registry import Tool, ToolContext, ToolRegistry
from app.agent.schemas import ChatRequest, StrictModel
from app.agent.service import TrafficAgent
from app.llm.client import LLMClient
from app.llm.config import LLMConfig
from app.llm.errors import AgentError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--timeout', type=int, default=30, choices=range(5, 61), metavar='5..60')
    parser.add_argument('--tools', action='store_true', help='Also verify a complete synthetic tool-call round trip')
    parser.add_argument('--vision', action='store_true', help='Also verify multiple synthetic image inputs; no business media')
    parser.add_argument('--video', action='store_true', help='Verify configured video sampling with a one-second synthetic clip')
    args = parser.parse_args()
    try:
        config = replace(LLMConfig.from_env(), timeout_seconds=args.timeout, review_timeout_seconds=args.timeout)
        config.require_enabled()
        client = LLMClient(config)
        message = client.complete([{'role': 'user', 'content': '服务连接测试，请仅回答：连接正常。'}], deadline=time.monotonic() + args.timeout)
        if message.get('_truncated') or not isinstance(message.get('content'), str) or not message['content'].strip():
            raise AgentError('empty_response', '没有收到最终文本回答。')
        result = {'model': config.model, 'text_ok': True}
        if args.vision:
            import io
            from PIL import Image
            from app.agent.media.processing import image_part
            count = config.max_images_per_request
            question = '第1张和第2张图片的主要颜色分别是什么？' if count > 1 else '第1张图片的主要颜色是什么？'
            parts = [{'type': 'text', 'text': '视觉连接测试：' + question + '只回答颜色名称。'}]
            for number in range(count):
                color = ('red', 'blue')[number % 2]
                output = io.BytesIO()
                Image.new('RGB', (128, 128), color=color).save(output, 'JPEG')
                parts.append({'type': 'text', 'text': f'图片{number + 1}'})
                parts.append(image_part(output.getvalue()))
            visual = client.complete([{'role': 'user', 'content': parts}], deadline=time.monotonic() + args.timeout)
            from app.llm.client import final_answer_text
            answer = final_answer_text(visual).lower()
            if (visual.get('_truncated') or not ('红' in answer or 'red' in answer)
                    or (count > 1 and not ('蓝' in answer or 'blue' in answer))):
                raise AgentError('vision_not_verified', '未能核对合成图片的颜色，请检查视觉接口和多图数量限制。')
            result['multi_image_ok'] = True
            result['image_count'] = config.max_images_per_request
        if args.video:
            import asyncio
            import tempfile
            from pathlib import Path
            from app.agent.media import MediaStore
            from app.agent.media.processing import run_ffmpeg
            with tempfile.TemporaryDirectory(prefix='weather-native-video-check-') as temporary:
                root = Path(temporary)
                video = root / 'synthetic.mp4'
                encoded = run_ffmpeg(['-v', 'error', '-f', 'lavfi', '-i', 'color=c=red:s=1280x720:r=30:d=1',
                                  '-an', '-c:v', 'libx264', '-preset', 'veryfast', '-threads', '1',
                                  '-pix_fmt', 'yuv420p', str(video)], timeout=10)
                if encoded.returncode:
                    raise AgentError('video_encode_failed', '合成视频生成失败。')
                store = MediaStore(root / 'private')
                async def upload():
                    async def chunks():
                        yield video.read_bytes()
                    return await store.save_upload(0, 'synthetic.mp4', chunks())
                attachment = asyncio.run(upload())
                response = TrafficAgent(client, ToolRegistry(), media_store=store).chat(
                    ChatRequest(clientRequestId='native-video-check', message=(
                        'Traffic review interface test with a synthetic video. Only describe the visible color, '
                        'cite a provided frame ID, and do not invent traffic violations.'), attachmentIds=[attachment.id]),
                    ToolContext(0, frozenset({'traffic.read'}), 'native-video-check'))
                evidence = response.evidence[0]
                expected = len(range(0, 30, config.video_frame_stride))
                if response.truncated or len(evidence.frames) != expected or evidence.analyzedFrameCount != expected:
                    raise AgentError('video_not_verified', f'原生视频复核未完整处理{expected}个采样点。')
                result.update(native_video_ok=True, sampled_frames=expected, sample_stride=config.video_frame_stride,
                              analyzed_frames=evidence.analyzedFrameCount)
        if args.tools:
            registry = ToolRegistry()
            registry.register(Tool('traffic_connection_probe', '获取合成连接测试状态；不读取真实业务数据。',
                                   StrictModel, 'traffic.read', lambda a, c: {'connection_test': 'ok', 'synthetic': True}))
            agent = TrafficAgent(LLMClient(replace(config, tools_enabled=True)), registry)
            response = agent.chat(ChatRequest(clientRequestId='connection-check', message='验证 Traffic 工具连接。必须先调用 traffic_connection_probe 工具，然后只说明工具连接是否正常。'),
                                  ToolContext(0, frozenset({'traffic.read'}), 'connection-check'))
            if response.truncated:
                raise AgentError('output_limit', '测试回答被截断，请检查输出预算。')
            if response.toolsUsed != ['traffic_connection_probe']:
                raise AgentError('tools_not_verified', '模型没有调用测试工具。')
            result['tool_round_trip_ok'] = True
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except AgentError as exc:
        print(json.dumps({'ok': False, 'code': exc.code, 'message': exc.message}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    sys.exit(main())
