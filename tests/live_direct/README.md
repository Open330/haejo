# Live Direct 실험판

배포용 Live 앱은 이 폴더의 코드를 링크하거나 실행하지 않는다. 전용 시험 앱도 인자를 주지 않으면 스크롤 복구와 클릭 확인을 끈다. 별도 빌드의 실행 인자 `--live-direct-recovery`로만 켠다. 진단 인자 `--direct-trace`는 기능을 켜지 않는다.

- `bash tests/live_direct/check.sh`는 권한이나 GUI 없이 타입 검사와 가짜 트리, 승인, 합성 페이지 시험을 실행한다.
- `bash setup/LiveDirect/build.sh`는 로컬 전용 시험 앱을 만든다. GUI 검증은 격리된 시험 환경의 Safari와 합성 페이지에서만 한다. `safari.html#complex`의 Top은 보이고 Bottom은 안쪽 스크롤 영역 아래에 있다. Covered는 가려져 있다.
- 기본값에서 Bottom은 거부되어야 한다. 복구를 켜고 Bottom을 요청한 뒤 카드에서 대상과 동작을 대조하고 한 번만 승인한다. 스크롤 뒤 Events 1, Choice bottom이 유지되는지 확인한다. 가림이 남거나 승인 조건이 바뀌면 Events 0이어야 한다. 시험 페이지에서 전송·결제·삭제는 실행하지 않는다.
- AXPress 반환만으로 업무의 성공을 판단할 수 없다. 같은 창·주소·경로·객체·라벨과 문맥이 유지되고 버튼의 AXExpanded가 false에서 true로 바뀐 뒤 두 차례 재탐색에서 유지될 때만 펼침을 표시한다. 일반 클릭, 페이지 이동, 무관한 텍스트 변경은 결과 미확인으로 표시한다. 입력은 별도의 값 재확인을 사용한다.
- 단계별 시간은 진단 로그에서 같은 generation과 phase의 step, elapsed_us를 비교한다. 첫 순회, 경로 검사, 새 순회, 최종 페이지 검사, 최종 문맥·경로·가림 검사를 구분한다. 로그에 페이지 내용이나 입력값을 넣지 않는다.
