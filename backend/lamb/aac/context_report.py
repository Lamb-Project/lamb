"""Content-free report: python -m lamb.aac.context_report /path/to/aac_logs."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path


def distribution(values):
    values = sorted(values)
    if not values:
        return {'count': 0, 'median': None, 'p95': None, 'max': None}
    return {'count': len(values), 'median': values[(len(values)-1)//2],
            'p95': values[math.ceil(len(values)*.95)-1], 'max': values[-1]}


def budget_summary(preflights, responses):
    measured, under, suspect, overruns = 0, 0, 0, 0
    for key, check in preflights.items():
        usage = responses.get(key, {}).get("usage") or {}
        actual = usage.get("prompt_tokens")
        if not check["allowed"] or actual is None:
            continue
        measured += 1
        under += actual > check["estimate"]
        overruns += actual + check["output_reserve"] + check["reasoning_reserve"] > check["operating_limit"]
        suspect += actual * 5 < check["prefix_prompt_tokens"] * 4
    return {
        "attempts": len(preflights),
        "stopped_before_send": sum(not row["allowed"] for row in preflights.values()),
        "matched_prompt_usage": measured,
        "prompts_above_estimate": under,
        "prompts_plus_reserves_above_limit": overruns,
        "suspected_prefix_truncations": suspect,
        "estimated_input_tokens": distribution([r["estimate"] for r in preflights.values()]),
        "system_and_tools_bytes": distribution([
            r["system_messages_json_bytes"] + r["tool_schema_json_bytes"] for r in preflights.values()]),
    }


def summarize(paths):
    requests, responses, turns, tools = {}, {}, {}, {}
    all_sessions, measured_sessions = set(), set()
    reductions, preflights = {}, {}
    malformed = 0
    for path in paths:
        with open(path, encoding='utf-8', errors='replace') as file:
            for line in file:
                try:
                    if '\ufffd' in line: raise ValueError('invalid encoding')
                    entry = json.loads(line)
                    sid, event, data = entry['session_id'], entry['event'], entry.get('data', {})
                    if not isinstance(data, dict):
                        raise ValueError('invalid data')
                    all_sessions.add(sid)
                    if event == 'context_request' and data.get('measurement_version') == 1:
                        if not isinstance(data.get('model'), str) or not isinstance(data.get('tool_results'), list): raise ValueError('invalid request')
                        for field in ('request_json_bytes', 'system_prompt_bytes', 'tool_schema_json_bytes'):
                            if type(data.get(field)) is not int: raise ValueError('invalid measurement')
                        for result in data['tool_results']:
                            if not isinstance(result, dict) or not isinstance(result.get('command'), str) or type(result.get('content_bytes')) is not int or type(result.get('message_index')) is not int: raise ValueError('invalid tool measurement')
                        requests[(sid, data['request_id'])] = data
                        measured_sessions.add(sid)
                        for result in data['tool_results']:
                            key = (sid, result['message_index'])
                            if result['content_bytes'] >= tools.get(key, {}).get('content_bytes', -1):
                                tools[key] = result
                    elif event == "context_preflight" and data.get("version") == 1:
                        for field in ("estimate", "prefix_prompt_tokens", "output_reserve", "reasoning_reserve",
                                      "operating_limit", "system_messages_json_bytes", "tool_schema_json_bytes"):
                            if type(data.get(field)) is not int or data[field] < 0:
                                raise ValueError("invalid budget measurement")
                        if type(data.get("allowed")) is not bool:
                            raise ValueError("invalid budget result")
                        preflights[(sid, data["request_id"])] = data
                        measured_sessions.add(sid)
                    elif event == 'context_response':
                        from lamb.aac.context_metrics import usage_counts
                        if not isinstance(data.get('outcome'), str): raise ValueError('invalid response')
                        data['usage'] = usage_counts(data.get('usage'))
                        responses[(sid, data['request_id'])] = data
                    elif event == 'context_reduction' and data.get('policy_version') == 1:
                        for field in ('results', 'before_bytes', 'after_bytes', 'unavailable'):
                            if type(data.get(field)) is not int or data[field] < 0:
                                raise ValueError('invalid result projection')
                        if data['after_bytes'] > data['before_bytes'] or data['unavailable'] > data['results']:
                            raise ValueError('invalid result projection totals')
                        reductions[(sid, data['turn_id'])] = data
                    elif event == 'context_turn':
                        if type(data.get('round_limit_reached')) is not bool: raise ValueError('invalid turn')
                        turns[(sid, data['turn_id'])] = data
                except (ValueError, KeyError, TypeError):
                    malformed += 1
    commands = defaultdict(list)
    for tool in tools.values():
        commands[tool['command']].append(tool['content_bytes'])
    sessions = {}
    providers = defaultdict(list)
    seen_turns = set()
    prefix_changes = Counter()
    for key, request in requests.items():
        sid = key[0]
        if isinstance(request.get("turn_id"), str):
            turn = (sid, request["turn_id"])
            if request.get("prefix_preserved") is False:
                prefix_changes["within_turn" if turn in seen_turns else "at_start"] += 1
            seen_turns.add(turn)
        row = sessions.setdefault(sid, {'session_id': sid, 'requests': 0, 'peak_request_json_bytes': 0,
                                      'peak_prompt_tokens': None, 'size_rejections': 0})
        row['requests'] += 1
        row['peak_request_json_bytes'] = max(row['peak_request_json_bytes'], request['request_json_bytes'])
        response = responses.get(key, {})
        tokens = (response.get('usage') or {}).get('prompt_tokens')
        if tokens is not None:
            row['peak_prompt_tokens'] = max(row['peak_prompt_tokens'] or 0, tokens)
            providers[request['model']].append(tokens)
        row['size_rejections'] += response.get('outcome') == 'context_rejected'
    return {
        'measurement_version': 1, 'sessions_seen': len(all_sessions),
        'sessions_measured': len(measured_sessions), 'sessions_without_measurements': len(all_sessions-measured_sessions),
        'malformed_lines': malformed, 'requests': len(requests),
        'preflight': budget_summary(preflights, responses),
        'message_prefix_changes': {k: prefix_changes[k] for k in ('at_start', 'within_turn')},
        'completed_result_projection': {
            'turns': len(reductions),
            'results_per_turn': distribution([r['results'] for r in reductions.values()]),
            'content_bytes_saved_per_turn': distribution([r['before_bytes'] - r['after_bytes'] for r in reductions.values()]),
            'turns_with_unavailable_references': sum(r['unavailable'] > 0 for r in reductions.values()),
        },
        'requests_without_response_observation': len(set(requests)-set(responses)),
        'requests_without_prompt_usage': sum((responses.get(k, {}).get('usage') or {}).get('prompt_tokens') is None for k in requests),
        'request_json_bytes': distribution([r['request_json_bytes'] for r in requests.values()]),
        'system_prompt_bytes': distribution([r['system_prompt_bytes'] for r in requests.values()]),
        'tool_schema_json_bytes': distribution([r['tool_schema_json_bytes'] for r in requests.values()]),
        'prompt_tokens_by_model': {m: distribution(v) for m,v in sorted(providers.items())},
        'outcomes': dict(Counter(r['outcome'] for k,r in responses.items() if k in requests)),
        'turns': len(turns), 'round_limit_turns': [dict(session_id=k[0], **r) for k,r in turns.items() if r['round_limit_reached']],
        'tool_result_content_bytes_by_command': {k: dict(distribution(v), total=sum(v)) for k,v in sorted(commands.items(), key=lambda pair: sum(pair[1]), reverse=True)},
        'sessions_by_peak_size': sorted(sessions.values(), key=lambda r:r['peak_request_json_bytes'], reverse=True),
        'notes': ['Bytes are UTF-8 compact JSON sizes, not tokens or a context-window estimate.',
                  'Tool results deduplicate by session and message position, retaining the largest observed size.',
                  'Projection savings count changed result content once per turn. Prefix changes measure message equality, not provider cache hits.',
                  'A drop of over 20% below an identical prefix can mean omitted input or partial usage reporting. Inspect the provider.',
                  'Historical uninstrumented requests cannot be reconstructed from truncated session logs.',
                  'Missing provider usage remains unknown, including interrupted streams.'],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', type=Path, help='Session JSONL file or private log directory')
    args = parser.parse_args()
    paths = sorted(args.path.rglob('*.jsonl')) if args.path.is_dir() else [args.path]
    print(json.dumps(summarize(paths), indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
