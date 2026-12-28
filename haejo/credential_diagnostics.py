"""Small, closed recovery hints; never interpolate screen or Vault contents."""
HINTS={
 'credential_target_missing':('login_field_missing','현재 로그인 화면에서 해당 필드를 다시 지정하세요.'),
 'credential_scope_mismatch':('destination_changed','위임한 앱·사이트와 현재 화면이 같은지 확인하세요.'),
 'credential_fill_failed':('field_input_failed','해당 필드의 상태를 확인하고 그 단계만 수정하세요.'),
 'credential_login_unverified':('login_result_pending','제출한 결과를 먼저 확인하세요. 제출 명령은 반복하지 않았습니다.'),
 'credential_submit_unverified':('submit_result_unknown','현재 결과를 확인한 뒤 이어갈 단계를 선택하세요.'),
 'credential_account_mismatch':('different_account','현재 계정이 위임한 계정과 다릅니다. 계정 전환 경로를 사용하세요.'),
 'keychain_locked':('keychain_locked','login 키체인 잠금을 해제한 뒤 같은 명령을 다시 실행하세요.'),
 'keychain_session_unavailable':('keychain_needs_screen_session','이 터미널(SSH 접속 등)은 Mac 화면 세션 밖이라 키체인을 쓸 수 없었어요. 키체인이 잠겼거나 항목이 잘못됐다고 판단한 것은 아니에요. Mac에서 연 터미널에서 같은 명령을 다시 실행하세요.'),
 'keychain_access_denied':('keychain_access_denied','키체인 확인 창에서 Haejo의 접근을 허용한 뒤 다시 실행하세요.'),
 'vault_locked':('vault_locked','연결된 Vault의 기존 인증 세션을 확인하세요.'),
 'credential_file_unavailable':('session_file_missing','등록한 세션 파일 경로를 확인하거나 기존 BW_SESSION을 사용하세요.'),
 'credential_grant_expired':('delegation_expired','이 위임의 만료 설정을 확인하세요.'),
 'credential_vault_changed':('vault_configuration_changed','Vault 연결이 바뀌었습니다. 이 연결을 사용할 위임을 갱신하세요.'),
}

_SSH_ENV=('SSH_CONNECTION','SSH_CLIENT','SSH_TTY')


def keychain_check(state,environ=None):
    """Doctor's optional keychain line: (check, line), from flags only.

    ``state`` is keychain_state()'s result, or None when it could not be read.
    A shell outside the Mac's screen session (ssh, a tmux server started over
    ssh) sees its own lock flag, not the desktop's, so that flag is reported as
    unknown rather than locked. Never reads an item and never suggests
    unlocking from a remote shell.
    """
    import os
    env=os.environ if environ is None else environ
    remote=any(env.get(k) for k in _SSH_ENV)
    if not isinstance(state,dict):
        return ({'available':None,'gui_session':None,'status':'unknown','remote':remote},
                '○ 키체인 — 상태를 확인하지 못했어요. Keychain 자격 증명은 선택 기능이라 다른 점검 결과에는 영향이 없어요.')
    gui=state.get('gui_session')
    if state.get('available'):
        return ({'available':True,'gui_session':gui,'status':'available','remote':remote},
                '✓ 키체인 사용 가능 (Keychain 자격 증명).')
    if gui is not True:
        where='SSH로 접속한 이 터미널은' if remote else '이 터미널은'
        return ({'available':False,'gui_session':gui,'status':'outside_screen_session','remote':remote},
                f'○ 키체인 — {where} Mac 화면 세션 밖에서 실행 중이라 여기서는 키체인 상태를 알 수 없어요. '
                '잠긴 것으로 판단하지 않았고, Mac 화면에서는 정상일 수 있어요. '
                'Keychain 자격 증명이 필요한 작업은 Mac에서 연 터미널에서 실행하세요.')
    return ({'available':False,'gui_session':gui,'status':'locked','remote':remote},
            '○ 키체인 — login 키체인이 잠겨 있어요. Keychain 자격 증명을 쓸 때 잠금을 해제하세요.')


def recovery(code,*,field=None,stage_index=0,submitted=False,completed_stages=0):
    reason,hint=HINTS.get(code,('credential_step_failed','이 단계의 연결과 화면 상태를 확인하세요.'))
    return {'reason':reason,'hint':hint,'field':field,'stage_index':stage_index,
            'completed_stages':completed_stages,'submit_repeated':False,
            'inspect_before_submit':submitted}
