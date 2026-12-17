# Ферментные мишени ChEMBL 37 в исследовательском профиле V37

Профиль продолжает v37-offline-0025 для IUPHAR 2026.3.1. Воспроизводит
шесть локальных решений в журнале evidence-enzymes.json. Это AI review
без утверждения человеком. Шаблон не разрешает эксплуатационную запись.

## Правила выбора

- V37-CI-CORE-v1. Для четырёх белков требуется одновременное подтверждение
  принадлежности к консервативному ядру комплекса I в Swiss-Prot, цепи
  того же вида в структуре, EC 7.1.1.2 и класса ChEMBL 10. Класс Enzyme
  характеризует участие в ферментном ядре. Самостоятельный катализ
  субъединицей из него не следует. Сохранены conflicting_activity_name и
  requires_review. Отдельные субстраты и подклассы не приписываются.
- V37-CATALYSIS-IDA-v1. Для человеческих TIMM50 и HMGA1 подтверждены
  прямое измерение активности соответствующего белка и конкретные GO MF
  с IDA. Публикация и производная аннотация учитываются как одно наблюдение.
  Выбор даёт приоритет измеренному катализу in vitro. Регуляторные
  функции и ограничения переноса на условия in vivo приведены в журнале.

Условия выше проверяются при отборе. При выполнении действующий
reviewed_target_effective_class читает замороженный справочник по
точной тройке ChEMBL, таксона и единственного UniProt. Прямые классы
IUPHAR и ранее заполненные решения сохранены. При смене версии, состава,
последовательности или аннотаций требуется новый отбор. Название и номер
EC по отдельности не активируют эти правила. PI4KAP2, овечья MT-CO2
и вспомогательные субъединицы не включены.

## Воспроизведение в пустом каталоге

```powershell
$src = 'configs/reference/iuphar/2026.3.1/sources'
$inputDir = 'configs/reference/iuphar/v37-offline'
$candidate = 'configs/reference/iuphar/v37-offline-0025-enzyme'
$dest = 'reports/local/v37-replay-0025-enzyme'
python -m scripts.engineering.qa.iuphar_snapshot_build `
  --acquisition "$src/acquisition/acquisition.json" `
  --acquisition-sha256 bae61522358800cd2e090524fc2d5517fadcf9784418373cb736b479003b1d02 `
  --coverage "$src/coverage/coverage.json" `
  --coverage-sha256 b5b06e9679bf776dc3ae222ffa57df8661d11f31ab8baaf4c51e671f0a95fc6e `
  --matching-policy-version hgnc-uniprot-reviewed-target-class-v3 `
  --supplemental-csv-dir "$src/reviewed" `
  --reviewed-inputs "$candidate/reviewed-inputs.json" `
  --reviewed-inputs-sha256 9b80792cd9afe646b6a34041aa83ab5b3d15b234f46b7c3a2630c2b7692bbdb5 `
  --gold-family-approvals "$inputDir/gold-family-approvals-v3.1.json" `
  --gold-family-approvals-sha256 516f38b34f1817cc513a90ffa87f60cc2f2d15fbcac4e712cb638723bfa836ce `
  --output-dir $dest
if ($LASTEXITCODE -ne 0) { throw 'Snapshot build failed' }
Copy-Item -LiteralPath "$candidate/profile-offline.template.json" -Destination "$dest/profile-offline.json"
Copy-Item -LiteralPath "$inputDir/evidence.json" -Destination $dest
Copy-Item -LiteralPath "configs/reference/iuphar/v37-offline-005/evidence-005.json" -Destination $dest
Copy-Item -LiteralPath "configs/reference/iuphar/v37-offline-0025/evidence-0025.json" -Destination $dest
Copy-Item -LiteralPath "$candidate/evidence-enzymes.json" -Destination $dest
```

Загрузите profile-offline.json через load_profile с require_acceptance=False.
Проверку сборки, ограничений идентичности и отказа в рабочем допуске
выполняет tests/unit/infrastructure/adapters/iuphar/test_v37_offline_profile.py.

SHA-256 профиля `fb7a8ff2e517e7a124343457c7f60610c9daba72400ccf059183d8d2109b20c4`.

SHA-256 снимка `f4fdcbcdb37bf03cef8779c2073c8ce09eebd935c42024f085bbeea2674f183b`.
