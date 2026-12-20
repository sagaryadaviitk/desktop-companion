"""The desktop's asynchronous question messages, distinct from runtime approvals."""

import hashlib
import json
import secrets
import threading


OPEN = '<send_user_message_question_reply>'
CLOSE = '</send_user_message_question_reply>'


def replies(text, *, include_skipped=False):
    if not isinstance(text, str):
        return []
    text = text.strip()
    if not text.startswith(OPEN) or not text.endswith(CLOSE):
        return []
    try:
        values = json.loads(text[len(OPEN):-len(CLOSE)])
    except ValueError:
        return []
    if isinstance(values, dict):
        values = [values]
    if not isinstance(values, list):
        return []
    return [value for value in values if isinstance(value, dict)
            and all(isinstance(value.get(key), str) for key in ('questionItemId', 'question', 'answer'))
            and (value['answer'].strip() or include_skipped)]


def _apply_reply(pending, kind, item):
    """Retire prompts in this turn without manufacturing delivery receipts."""
    if kind == 'steeringUserMessage':
        if item.get('status') != 'accepted':
            return
        content = item.get('input')
        client = item.get('clientUserMessageId')
    elif kind == 'userMessage':
        content = item.get('content')
        client = item.get('clientId')
    else:
        return
    if not isinstance(content, list):
        return
    # A structured answer or explicit skip affects only the named item.
    # Malformed envelopes must never fall through to ordinary chat input.
    text = '\n'.join(part['text'] for part in content if isinstance(part, dict)
                     and part.get('type') == 'text' and isinstance(part.get('text'), str)).strip()
    if text.startswith(OPEN):
        for reply in replies(text, include_skipped=True):
            pending.pop(reply['questionItemId'], None)
        return
    # A desktop Skip can be local to the window. Once the user continues in
    # the regular composer, older ordinary prompts should stop interrupting
    # them. Never infer a reply from background events or assistant prose.
    metadata = item.get('internal_chat_message_metadata_passthrough')
    kinds = metadata.get('content_item_kinds') if isinstance(metadata, dict) else None
    if isinstance(kinds, list) and 'user.heartbeat' in kinds:
        return
    if not isinstance(client, str) or not client or not text:
        return
    if text.startswith(('<environment_context>', '# AGENTS.md instructions', '<external_codex_apps_open_page>',
                        '<heartbeat>', '<codex_delegation>', '<in-app-browser-context')) and '## My request:' not in text:
        return
    pending.clear()


def pending_questions(rows, redact):
    """Use persisted async metadata and accepted replies, never infer questions from prose.

    Rows are chronological and independent of the conversation's visible history page.
    The caller scopes rows to the latest in-progress turn, matching the desktop.
    """
    pending = {}
    for row in rows:
        kind = row['item_type']
        if not pending and kind != 'agentMessage':
            continue
        try:
            value = json.loads(row['item_json'])
        except (TypeError, ValueError):
            continue
        if not isinstance(value, dict):
            continue
        if kind == 'agentMessage' and value.get('delivery') == 'async':
            questions = value.get('questions')
            if not isinstance(questions, list):
                continue
            for index, question in enumerate(questions):
                if not isinstance(question, dict) or not isinstance(question.get('title'), str):
                    continue
                options = question.get('options') or []
                if not isinstance(options, list) or any(not isinstance(option, str) for option in options):
                    continue
                identity = json.dumps(['request_user_input_async', row['item_id'], index], separators=(',', ':'))
                title = redact(question['title'])
                options = [redact(option) for option in options]
                revision = hashlib.sha256(json.dumps([identity, title, options]).encode()).hexdigest()
                pending[identity] = {'id': identity, 'message_id': row['item_id'], 'index': index,
                                     'title': title, 'options': options, 'revision': revision,
                                     'timestamp': row['created_at_ms'], 'delivery': 'unanswered'}
        elif pending:
            _apply_reply(pending, kind, value)
    return list(pending.values())


def live_question_ids(turn):
    """Mirror the owner's unanswered-async-question status for its latest turn."""
    if not isinstance(turn,dict) or turn.get('status')!='inProgress' or not turn.get('turnId'):return []
    pending={}
    for item in turn.get('items',[]):
        if not isinstance(item,dict):continue
        if item.get('type')=='agentMessage' and item.get('delivery') in (None,'async') and isinstance(item.get('questions'),list):
            for index,question in enumerate(item['questions']):
                if not isinstance(question,dict) or not isinstance(question.get('title'),str):continue
                pending[json.dumps(['request_user_input_async',item.get('id'),index],separators=(',',':'))]=True
        elif pending:
            _apply_reply(pending, item.get('type'), item)
    return list(pending)


def answer_envelope(question, answer):
    return OPEN + '\n' + json.dumps([{'questionItemId': question['id'], 'question': question['title'],
                                    'answer': answer}], ensure_ascii=False) + '\n' + CLOSE


def answer_identity(thread_id, question):
    return 'answer-' + hashlib.sha256(json.dumps([thread_id, question['id'], question['revision']]).encode()).hexdigest()


def queued_question_answers(instructions):
    return {reply['questionItemId']: reply['answer'] for item in instructions for reply in replies(item['text'])}


class AnswerReceiver:
    """Short-lived local reader shared by the loopback and paired servers.

    An agent can explicitly wait for answers in its current turn when its
    desktop has no writable owner. Only the exact question revision can wake
    it. Nothing is enqueued or saved here, and approvals never enter this path.
    """
    def __init__(self):
        self.lock = threading.Condition()
        self.waiting = {}
        self.pending = {}
        self.readers = 0

    def ready(self, identity):
        with self.lock:
            return identity in self.waiting

    def wait(self, identities, timeout=8):
        slot = {}
        with self.lock:
            if self.readers >= 8 or len(self.waiting) + len(identities) > 128 or any(i in self.waiting for i in identities):
                raise ValueError('A reader is already waiting.')
            self.readers += 1
            self.waiting.update(dict.fromkeys(identities, slot))
            try:
                self.lock.wait_for(lambda: bool(slot), timeout)
                return dict(slot)
            finally:
                self.readers -= 1
                for identity in identities:
                    self.waiting.pop(identity, None)

    def deliver(self, identity, reply, timeout=3):
        with self.lock:
            slot = self.waiting.get(identity)
            if slot is None or slot:
                return False
            receipt = secrets.token_hex(24)
            event = self.pending[receipt] = threading.Event()
            slot.update(reply=reply,receipt=receipt)
            self.lock.notify_all()
        try:
            if not event.wait(timeout):
                raise TimeoutError('Local reader did not acknowledge the answer.')
            return True
        finally:
            with self.lock:
                self.pending.pop(receipt,None)

    def acknowledge(self, receipt):
        with self.lock:
            event = self.pending.get(receipt)
            if not event or event.is_set():
                return False
            event.set()
            return True
