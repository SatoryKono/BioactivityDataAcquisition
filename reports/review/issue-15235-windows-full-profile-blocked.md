# Паспорт BLOCKED: issue #15235 Windows full-profile

**Issue:** [#15235](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/15235)  
**Вердикт:** `BLOCKED`  
**Gate `windows_full_profile`:** `CANNOT_VERIFY`  
**`release_passed`:** не объявлялся `true`  
**Receipt `windows_full_profile`:** не подавался  
**Дата проверки UTC:** 2026-12-24T18:05:21Z  

Этот паспорт фиксирует, что Windows full-profile в среде текущего прогона выполнить нельзя. Linux-прогон не подменял Windows. Receipt не имитировался. Статус `CANNOT_VERIFY` на `PASS` не менялся.

## Критерии приёмки

| Критерий | Результат |
| --- | --- |
| Прогон Windows full-profile на реальном Windows host | не выполнен |
| `powershell` или `pwsh` доступны и команда реально запущена | нет: обе команды отсутствуют в среде прогона, exit 127 |
| Receipt `windows_full_profile` подан verifier только по этому прогону | нет |
| `CANNOT_VERIFY` не меняется на `PASS` без Windows evidence | соблюдено |
| `release_passed=true` не объявляется из-за одного Windows receipt | соблюдено; `release_passed=true` не объявлялся |

## SHA

| Поле | Значение |
| --- | --- |
| Candidate из issue | `6930d9978764a3403d80b10263236334b96b79c0` |
| Текущий `origin/main` этой проверки | `c6297c9c1245db67ad52a254610103681b6c76c7` |
| Issue SHA — предок текущего `origin/main` | нет (`git merge-base --is-ancestor` exit 1) |
| Ветка паспорта | `cursor_back/issue-15235-windows-blocked-1d95` |

Смена `origin/main` не закрывает Windows-остаток: реального Windows-прогона нет.

## Среда текущего cloud-прогона

Источник: команды на этой VM, журнал `/opt/cursor/artifacts/linux-host-probe.txt`, SHA-256 `b02f0f4eaef8936b54a5a3a83db3a9fb909a1a73625f696bcdcd12254cc2b278`.

| Проверка | Факт |
| --- | --- |
| `uname -a` | `Linux cursor 6.12.120+ #1 SMP PREEMPT_DYNAMIC Mon Dec 21 16:09:02 UTC 2026 x86_64 x86_64 x86_64 GNU/Linux` |
| OS | Ubuntu 24.04.4 LTS |
| `platform.system()` | `Linux` |
| `os.name` / `sys.platform` | `posix` / `linux` |
| Cloud environment platform | `ubuntu` |
| `usePrivateWorker` | `false` |
| `privateWorkerId` | `null` |
| `command -v powershell` | отсутствует, exit 1 |
| `command -v pwsh` | отсутствует, exit 1 |
| `powershell -NoProfile ...` | `command not found`, exit 127 |
| `pwsh -NoProfile ...` | `command not found`, exit 127 |
| `/mnt/c/Windows` | нет, `ls` exit 2 |
| `WSL_DISTRO_NAME` | unset |
| `/dev/kvm` | нет |
| `wine` / `qemu-system-x86_64` / `docker` | отсутствуют |
| Grafana `:3000/api/health` | connection refused, curl exit 7 |
| Grafana restart | не выполнялся |
| Live panel `2005` | не снималась |
| Пороги `4.5` / `3` | не менялись |

Итог среды прогона: Windows host отсутствует. `powershell=false`. `pwsh=false`. Windows full-profile не запускался и не имитировался.

Текст блокера: «Windows host отсутствует. powershell и pwsh отсутствуют. Windows full-profile не имитировался.»

## Попытка доступа к заявленным Windows worker

Cursor listing показывает три self-hosted worker на `DESKTOP-AITNV0T` с label `cursor.private_worker.os=windows`. Текущий прогон на них не размещён.

Read-only probe был запущен на:

- `d:\github\BioactivityDataAcquisition` (`bc-eccc7a57-7cfd-5ec4-a272-181f3319bfc5`)
- `E:\github\BioactivityDataAcquisition-src` (`bc-d83464d4-dc5d-58db-9005-0c63244a0b6e`)

Ни одна probe-команда (`hostname`, `$PSVersionTable`, `where.exe powershell`, `powershell -NoProfile ...`, `pwsh`, `git rev-parse`, `Test-Path C:\Windows`) не дала stdout. Shell был отклонён хуком до исполнения:

```
Rejected: Tool blocked because this hook is configured to fail closed (block when it fails). Hook "python .cursor/hooks/gate.py" failed with exit code 127: python:
The term 'python' is not recognized as a name of a cmdlet, function, script file, or executable program.
```

Метаданные сессии worker (`win32 10.0.19045`, shell `powershell`) не являются выводом команд и не считаются Windows evidence. `powershell`/`pwsh` на этих worker фактически не вызывались. Windows full-profile там не запускался.

Облачные среды этого principal: одна среда `SatoryKono/BioactivityDataAcquisition`, platform `ubuntu`. Отдельной Windows cloud VM нет.

## Что не делалось

- Windows full-profile на Linux не имитировался.
- Receipt verifier не подавался.
- `windows_full_profile` не переводился в `PASS`.
- `release_passed=true` не объявлялся.
- Grafana не перезапускалась.
- Live panel `2005` не снималась.
- Пороги `4.5` / `3` не снижались.
- PR не открывался: критерии закрытия не выполнены.

## Остаток

Нужен реальный Windows host, на котором `powershell` или `pwsh` запускается, и фактический Windows full-profile. После этого receipt можно подавать только по тому прогону. Даже появление Windows receipt само по себе не даёт `release_passed=true`, пока остальные gate RF-005 не закрыты.
