"""Host-side, fresh-name TextEdit save receipts; no native backend selection."""
from __future__ import annotations

import os
import hashlib
import stat
import threading
from copy import deepcopy
from pathlib import Path

from .artifact_receipt import ArtifactReceiptError
from .native_document import FORMAT_MENU_PLAIN_TITLES
from .rtf_receipt import FreshRTFReceipt, _ReadbackPending
from .commit_evidence import (SavePanelCommitPreparation, save_panel_dispatch_parameters,
                              _event_binding_matches, CommitEvidence, ArtifactEvidence, DocumentSaveEvidence)


TARGET = 'com.apple.TextEdit'
FRONT_APP_NOT_ALLOWED = 'macOS가 지금 맨 앞에 있는 앱을 Haejo Helper에 허용하지 않아 입력 위치를 확인하지 못했습니다.'
SNAPSHOT_CAPABILITY = 'evidence.document_snapshot'


class TextEditReceiptUnavailable(ArtifactReceiptError):
    """The driver cannot independently witness the document being saved."""


def explain_save_as_menu_refusal(path, reply):
    """Explain a definite refusal before the TextEdit Save As panel opens."""
    if (reply.get('type') != 'error' or reply.get('error') != 'action_failed'
            or reply.get('reason_code') != 'menu_preparation_failed'
            or reply.get('effect') != 'not_started'
            or not isinstance(path, list) or len(path) != 2
            or path[0] not in ('File', '파일', ['File', '파일'])):
        return reply
    labels = path[1] if isinstance(path[1], list) else [path[1]]
    if not labels or any(label not in ('Save As…', '별도 저장…', '다른 이름으로 저장…') for label in labels):
        return reply
    reason = reply.get('detail')
    if reason == 'window observation or process changed':
        cause = 'TextEdit 창이나 앱의 상태가 바뀌었습니다.'
    elif reason == 'user focus query failed':
        cause = '현재 포커스를 확인하지 못했습니다.'
    elif reason == 'user focus not allowed':
        return {**reply, 'detail': f'{FRONT_APP_NOT_ALLOWED} 저장 명령은 보내지 않았습니다. '
                f'TextEdit를 맨 앞으로 가져온 뒤 다시 시도하세요. ({reason})'}
    else:
        return reply
    return {**reply, 'detail': f'{cause} 저장 명령은 보내지 않았습니다. 앱 전환이 끝난 뒤 '
            f'원본 문서가 열려 있고 저장 대화상자가 없는지 확인한 다음 다시 시도하세요. ({reason})'}


def _rtf_source_identity(path):
    """Corroborate an existing source without importing or executing its contents."""
    if not isinstance(path, str) or not path.lower().endswith('.rtf'):
        return None
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or os.read(descriptor, 6) != b'{\\rtf1':
                return None
            named = os.stat(path, follow_symlinks=False)
            identity = (info.st_dev, info.st_ino)
            if stat.S_ISREG(named.st_mode) and (named.st_dev, named.st_ino) == identity:
                return identity
        finally:
            os.close(descriptor)
    except OSError:
        return None
    return None


def _unverified_plain_source(result, path):
    witness = result.get('mode_witness')
    if (result.get('editing_mode') == 'plain_text' and result.get('save_panel') is None
            and isinstance(witness, dict) and witness.get('source') == 'format_menu'
            and isinstance(witness.get('menu_title'), str)
            and witness['menu_title'] in FORMAT_MENU_PLAIN_TITLES
            and witness.get('menu_enabled') is False and witness.get('title_current_verified') is False
            and witness.get('main_window_before') is True and witness.get('main_window_after') is True):
        return _rtf_source_identity(path)
    return None


def _snapshot(driver, token=None, *, event=None):
    commit_snapshot = getattr(driver, 'document_snapshot_for_commit', None)
    result = (commit_snapshot(TARGET, document_token=token, event=event)
              if event is not None and callable(commit_snapshot)
              else driver.document_snapshot(TARGET, document_token=token))
    if (not isinstance(result, dict) or result.get('type') != 'document_snapshot'
            or not isinstance(result.get('document_token'), str)
            or not result['document_token']
            or not isinstance(result.get('text'), str)
            or result.get('text_complete') is not True
            or 'document_path' not in result):
        raise TextEditReceiptUnavailable('complete supported document snapshot unavailable')
    if token is not None and result['document_token'] != token:
        raise ArtifactReceiptError('document identity changed')
    path = result['document_path']
    if path is not None and (not isinstance(path, str) or not os.path.isabs(path)
                             or '\0' in path or os.path.realpath(path) != path):
        raise TextEditReceiptUnavailable('document path must be canonical absolute or None')
    source_identity = None
    if result.get('editing_mode') != 'rich_text':
        # A disabled Format menu may show the mode of a previous window. An
        # existing RTF can enter preparation, but the actual Save still needs
        # an independently verified RTF panel for the same pinned document.
        if token is None and event is None:
            source_identity = _unverified_plain_source(result, path)
        if source_identity is None:
            raise TextEditReceiptUnavailable('TextEdit rich-text mode unavailable; check the open RTF document')
    # Do not retain a mutable backend response as the trusted expectation.
    snapshot = {key: result[key] for key in
            ('document_token', 'text', 'text_complete', 'document_path', 'editing_mode')}
    snapshot['save_panel'] = deepcopy(result.get('save_panel'))
    snapshot['source_rtf_identity'] = source_identity
    return snapshot


class TextEditReceipt:
    """One predetermined new RTF path containing the original exact plain text.

    Only canonical ~/Downloads is supported. Rich-text formatting/attachments
    are not certified. The backend owns and validates the opaque document token
    across observations, process restarts, window replacement, and connections.
    """
    def __init__(self, driver, *, target, directory, filename,
                 timeout_seconds=3.0, poll_interval=.02):
        if target != TARGET:
            raise ValueError('TextEdit receipt requires explicit com.apple.TextEdit target')
        if (SNAPSHOT_CAPABILITY not in (getattr(driver, 'capabilities', ()) or ())
                or 'action.click.save_panel_guard' not in (getattr(driver, 'capabilities', ()) or ())
                or not callable(getattr(driver, 'document_snapshot', None))):
            raise TextEditReceiptUnavailable('driver lacks document snapshot or native save-panel guard')
        directory = os.fspath(directory)
        expected_directory = str((Path.home() / 'Downloads').resolve())
        if directory != expected_directory:
            raise ValueError('only the canonical Downloads directory is supported')
        if (not isinstance(filename, str) or not filename.endswith('.rtf')
                or filename in ('.rtf', '.', '..') or '/' in filename
                or '\\' in filename or '\0' in filename):
            raise ValueError('filename must be an explicit single-component .rtf name')
        self._driver = driver
        self._prepare_attempted = False
        self._prepare_lock = threading.Lock()
        self._initial = _snapshot(driver)
        self._expected_panel = dict(document_token=self._initial['document_token'],
                                    directory=directory, filename=filename, format='rtf')
        self._receipt = FreshRTFReceipt(directory, filename, self._initial['text'],
                                        document_path=self._after_document_path,
                                        timeout_seconds=timeout_seconds,
                                        poll_interval=poll_interval)

    @property
    def readback_diagnostic(self):
        return self._receipt.readback_diagnostic

    @property
    def commit_expected(self):
        return {**self._receipt.commit_expected, 'artifact_evidence_scope':'document_save',
                'source_document_path': self._initial['document_path'],
                'document_identity_sha256': self._document_identity()}

    def _document_identity(self):
        return hashlib.sha256(self._initial['document_token'].encode()).hexdigest()

    def _current(self, *, event=None):
        current = _snapshot(self._driver, self._initial['document_token'], event=event)
        if current['text'] != self._initial['text']:
            raise ArtifactReceiptError('document text changed after save preparation')
        return current

    def prepare_commit(self, event):
        with self._prepare_lock:
            if self._prepare_attempted:
                raise ArtifactReceiptError('adapter already prepared a commit')
            self._prepare_attempted = True
        identifier, digest = event.get('event_id'), event.get('action_digest')
        if not _event_binding_matches(event, identifier, digest):
            raise ArtifactReceiptError('save requires a valid event binding')
        if event.get('target') != TARGET:
            raise ArtifactReceiptError('commit belongs to a different application')
        action = event.get('action')
        obs_id = event.get('obs_id')
        if (not isinstance(obs_id, str) or not obs_id.strip()
                or not isinstance(action, dict)
                or set(action) != {'name', 'element_index'}
                or action['name'] != 'click'
                or type(action['element_index']) is not int
                or action['element_index'] < 0):
            raise ArtifactReceiptError('save requires an observation-bound button click')
        current = self._current(event=event)
        if not _event_binding_matches(event, identifier, digest):
            raise ArtifactReceiptError('commit changed during preparation')
        source = self._initial['document_path']
        source_identity = self._initial['source_rtf_identity']
        if (current['document_path'] != source
                or source_identity is not None and _rtf_source_identity(source) != source_identity):
            raise ArtifactReceiptError('source document changed before commit')
        panel = current['save_panel']
        if (not isinstance(panel, dict) or any(
                panel.get(key) != value for key, value in self._expected_panel.items())):
            raise ArtifactReceiptError('save panel document, destination, name, or format mismatch')
        control = panel.get('commit_control')
        # The backend must derive this from its live native element map, not
        # from the requested action or a label such as "Save". This gate does
        # not replace native identity/settings revalidation at dispatch.
        if (not isinstance(control, dict) or control.get('obs_id') != obs_id
                or control.get('enabled') is not True
                or control.get('action') != action
                or type(control.get('action', {}).get('element_index')) is not int):
            raise ArtifactReceiptError('action is not the observed save-panel commit control')
        token = panel.get('panel_token')
        if not isinstance(token, str) or not token or len(token) > 128:
            raise ArtifactReceiptError('save panel lacks a bounded native token')
        prepared = SavePanelCommitPreparation(identifier, digest,
            obs_id, token, self._receipt.prepare_commit(event))
        save_panel_dispatch_parameters(event, prepared, getattr(self._driver, 'capabilities', ()))
        return prepared

    def _after_document_path(self):
        # FreshRTFReceipt checks the returned path against its predetermined path.
        # The native pin already validates window/body/process identity. After
        # dispatch only text and the new URL are needed: do not re-read menus,
        # attachments or observe again on every file-readback poll.
        if ('evidence.document_text' in (getattr(self._driver, 'capabilities', ()) or ())
                and callable(getattr(self._driver, 'document_text', None))):
            from .document_snapshot import _body
            token = self._initial['document_token']
            reply = self._driver.document_text(TARGET, document_token=token)
            # Native readback can straddle the URL change while the pin still
            # matches. Discard that sample and let the bounded receipt re-read.
            if (isinstance(reply, dict) and reply.get('type') == 'error'
                    and reply.get('error') == 'document_snapshot_unavailable'
                    and reply.get('effect') == 'not_started'
                    and reply.get('detail') == 'document path changed during observation'):
                raise _ReadbackPending('document path changed during readback')
            current = _body(reply, token)
            if current['text'] != self._initial['text']:
                raise ArtifactReceiptError('document text changed after save preparation')
            return current['document_path']
        return self._current()['document_path']

    def after_commit(self, event, driver_result, context):
        if type(context) is not SavePanelCommitPreparation:
            raise ArtifactReceiptError('save requires a typed native dispatch attachment')
        save_panel_dispatch_parameters(event, context, getattr(self._driver, 'capabilities', ()))
        proof = self._receipt.after_commit(event, driver_result, context.receipt_context)
        if proof is None:
            return None
        if type(proof) is not CommitEvidence or type(proof.evidence) is not ArtifactEvidence:
            raise ArtifactReceiptError('fresh save readback evidence unavailable')
        artifact = proof.evidence
        return CommitEvidence(proof.event_id, proof.action_digest,
            DocumentSaveEvidence(artifact.receipt_id, artifact.path, artifact.sha256,
                self._initial['document_path'], self._document_identity(), context.obs_id))


def make_textedit_receipt(driver, *, target, directory, filename,
                          timeout_seconds=3.0, poll_interval=.02):
    """Explicit host parameters only: never infer a destination from a flow name."""
    return TextEditReceipt(driver, target=target, directory=directory, filename=filename,
                           timeout_seconds=timeout_seconds, poll_interval=poll_interval)
