# 공개 프린터 실사진으로 확인한 엉킴 판독

2026년 12월 14일 · printowl 0.3.0 · 단일 프레임 · 실사진 재생

**모델이 엉킴 라벨이 붙은 사진 9장을 모두 놓쳤습니다.** 26장 모두 정상으로 분류했습니다. 정상 판정이나 알림이 없다는 사실로 출력 상태를 확정할 수 없습니다. 직접 카메라를 확인하세요. 현재 P1S의 자동 일시정지는 꺼져 있습니다.

| 사전에 고정한 라벨 | 엉킴 판독 | 정상 판독 | 보류 또는 오류 |
| --- | ---: | ---: | ---: |
| 엉킴 9장 | 0 | 9 | 0 |
| 결함 표시 없음 17장 | 0 | 17 | 0 |

이 표본에서 미탐률은 **9/9 (100%)**, 오탐률은 **0/17 (0%)**입니다. 양성 판정이 없어 정밀도는 계산할 수 없습니다. 모델의 판독 시간 중앙값은 12.19초였고 범위는 12.06~16.70초였습니다. 시간은 M4에서 측정했습니다.

## 어떻게 측정했나

1. [SKZ 원본](https://huggingface.co/datasets/DasKunststoffZentrumSKZ/Errors_Additive_Manufacturing_Plattform_Cam/tree/ca192db90b68cd5df4f8a0adcd7dbb9c1b8699fa)을 포함하는 [Alex Ultra 배포본의 고정 버전](https://huggingface.co/datasets/Alex-Ultra/3d-cli-print-monitoring-frames/tree/4e51f01634fd54ff2a70c9d4158d6e461da83eff)에서 판독 전 아래 조건 전체를 선택했습니다. 배포본의 test 구분을 사용했습니다. 원본의 학습·검증·시험 구분과는 다릅니다.
2. `source=skz-platform`, `split=test`, `training_eligible=true`, `synthetic=false`인 `spaghetti`와 `no_annotated_failure` 사진의 SHA-256을 대조했습니다. 중복 없는 1920×1080 JPEG 26장, 7개 그룹이었습니다. 각 결과의 프레임 해시를 입력 파일과 다시 대조했습니다.
3. [현재 판독 함수](../guardian/local_vision.py)로 사진 한 장씩 개인 정상 예시 없이 처리했습니다. 로컬 Ollama 모델은 `qwen3.5:9b-q4_K_M`이고 temperature 0, num_predict 192, think false입니다. 모델에는 정답이나 파일명을 주지 않았습니다. 사전 라벨과 판독 결과는 별도로 집계했습니다.
4. `loose_filament`를 양성, `normal`을 음성으로 집계했습니다. 모델이 모든 사진의 화질을 `ok`로 돌려주었고 요청 오류가 없었습니다. 연속 감지, 5분 반복 알림, 프린터 제어는 시험하지 않았습니다.

**한계**　양성은 3개 그룹에서 왔고 같은 출력의 연속 사진이 포함될 수 있습니다. 결함 표시가 없는 사진에도 라벨 누락이 있을 수 있습니다. 실제 사용자의 P1S와 렌즈·조명·필라멘트가 다르고 인텔 서버의 추론 속도도 이 시험에서 측정하지 않았습니다. 독립된 다른 출력 작업을 확보해 다시 평가하기 전에는 정확도 개선을 주장하지 않습니다.

사진 출처는 Das Kunststoff-Zentrum SKZ, 프로젝트 16IS23050B입니다. Alex Ultra 배포본의 해당 항목은 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)으로 표시됩니다. 아래는 검증용 식별자와 집계 결과입니다. 원본 사진은 포함하지 않았습니다.

## 평가 항목

| 배포본 ID | 사전 라벨 | 판독 |
| --- | --- | --- |
| 1cb0475b6ab3f932 | spaghetti | normal |
| 4cd16647b6925608 | spaghetti | normal |
| 62f39bc1e520e61a | spaghetti | normal |
| c78f090b5bb62143 | spaghetti | normal |
| 4dbb1f8d516eb94a | spaghetti | normal |
| 7a317ad08a9966c4 | spaghetti | normal |
| e450876f50c248b6 | spaghetti | normal |
| f2a8766a8a58e676 | spaghetti | normal |
| 099147c9dbf45e0e | spaghetti | normal |
| 6a4ac56b920d012a | no_annotated_failure | normal |
| a53167f43022e9ee | no_annotated_failure | normal |
| 3371c713fe66ff1e | no_annotated_failure | normal |
| 651d0335b9654dbd | no_annotated_failure | normal |
| 9876c49665a50dc8 | no_annotated_failure | normal |
| ad38b93d1290aae0 | no_annotated_failure | normal |
| 4a5f0b707575a861 | no_annotated_failure | normal |
| 5b5415d2d2a0cc1a | no_annotated_failure | normal |
| bb1ae162ca14a4fb | no_annotated_failure | normal |
| 6431ebef76a811e8 | no_annotated_failure | normal |
| 6aab6e750fe77f8d | no_annotated_failure | normal |
| 862b1580b0e12ba6 | no_annotated_failure | normal |
| a6fb7304308269c1 | no_annotated_failure | normal |
| 1e7bc1ddeb717b58 | no_annotated_failure | normal |
| 3ed1326294b9dc23 | no_annotated_failure | normal |
| 4e98b0f84c8b2cb9 | no_annotated_failure | normal |
| 6baafd544540193e | no_annotated_failure | normal |
