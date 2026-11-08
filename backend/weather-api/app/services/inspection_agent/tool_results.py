"""Shared validation, preserving the existing RAG source safety boundary."""
from copy import deepcopy


def _collect_knowledge_sources(result, sources, chunk_ids):
    """Collect bounded public metadata from validated, actually returned chunks."""
    if (type(result.get('found')) is not bool or not isinstance(result.get('chunks'), list)
            or type(result.get('returned_count')) is not int):
        raise ValueError('invalid knowledge result contract')
    if result.get('found') is not True:
        if result.get('chunks') not in ([], None) or result.get('returned_count') != 0:
            raise ValueError('invalid empty knowledge result')
        return
    chunks = result.get('chunks')
    if (not isinstance(chunks, list) or not 1 <= len(chunks) <= 5
            or result.get('returned_count') != len(chunks)):
        raise ValueError('invalid knowledge chunks')
    validated = []
    for chunk in chunks:
        required = ('document_id', 'chunk_id', 'title', 'section', 'page', 'source',
                    'document_version', 'knowledge_status', 'approval_status', 'content')
        if (not isinstance(chunk, dict) or any(key not in chunk for key in required)
                or any(not isinstance(chunk[key], str) for key in required if key != 'page')
                or not chunk['document_id'] or len(chunk['document_id']) > 256
                or not chunk['chunk_id'] or len(chunk['chunk_id']) > 256
                or not chunk['title'] or len(chunk['title']) > 300
                or len(chunk['section']) > 500
                or not chunk['document_version'] or len(chunk['document_version']) > 128
                or chunk['knowledge_status'] not in {'verified', 'experimental', 'planned'}
                or len(chunk['approval_status']) > 500
                or chunk['page'] is not None
                and (type(chunk['page']) is not int or chunk['page'] < 1)):
            raise ValueError('invalid knowledge metadata')
        validated.append(chunk)
    bounded = []
    for chunk in validated:
        identity = (chunk['document_id'], chunk['chunk_id'])
        source_id = chunk_ids.get(identity)
        if source_id is None:
            if len(sources) >= 5:
                continue
            source_id = True
            chunk_ids[identity] = source_id
            sources.append({
                'document_id': chunk['document_id'],
                'chunk_id': chunk['chunk_id'],
                'title': chunk['title'][:300],
                'section': chunk['section'][:500],
            })
        bounded.append(chunk)
    result['chunks'] = bounded
    result['returned_count'] = len(bounded)
    result['found'] = bool(bounded)
    result['code'] = 'knowledge_found' if bounded else 'knowledge_no_match'


def validate_result(name, result):
    if not isinstance(result, dict) or type(result.get('success')) is not bool:
        raise ValueError('invalid tool response')
    if name == 'search_inspection_knowledge' and result['success']:
        _collect_knowledge_sources(deepcopy(result), [], {})
