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
    args = parser.parse_args()
    try:
        config = replace(LLMConfig.from_env(), timeout_seconds=args.timeout)
        config.require_enabled()
        client = LLMClient(config)
        message = client.complete([{'role': 'user', 'content': '服务连接测试，请仅回答：连接正常。'}], deadline=time.monotonic() + args.timeout)
        if message.get('_truncated') or not isinstance(message.get('content'), str) or not message['content'].strip():
            raise AgentError('empty_response', '没有收到最终文本回答。')
        result = {'model': config.model, 'text_ok': True}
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
