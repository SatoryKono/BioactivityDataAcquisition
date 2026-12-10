# Dashboard adaptive profile - duplicate run registry

- Workflow: .github/workflows/dashboard-adaptive-profile.yml
- Window: 2026-11-09T00:00:00Z .. 2026-12-09T21:44:48Z
- Collected at: 2026-12-09T19:29:35.462901+00:00
- Comparisons refreshed at: 2026-12-09T22:00:17.069861+00:00

The registry separates candidates from confirmed savings. A candidate
pair is a push lane and a pull request lane that ran for the same
head commit. A confirmed saving needs equal effective inputs, a
duplicate rule decision and two successful lanes. Runner minutes and
the critical path are counted once per push lane.

| Metric | Value |
| --- | --- |
| runs_observed | 654 |
| push_runs | 324 |
| pull_request_runs | 330 |
| candidate_pairs | 156 |
| candidate_push_runs | 156 |
| candidate_runner_minutes | 494.0 |
| candidate_jobs | 485 |
| candidate_wall_minutes | 182.4 |
| identical_tree_pairs | 140 |
| equivalent_input_pairs | 16 |
| equivalent_pairs | 156 |
| equivalent_push_runs | 156 |
| equivalent_runner_minutes | 494.0 |
| equivalent_jobs | 485 |
| distinct_input_pairs | 0 |
| unverified_pairs | 0 |
| matching_conclusion_pairs | 149 |
| matching_conclusion_runner_minutes | 468.1 |
| matching_conclusion_wall_minutes | 174.1 |
| conclusion_divergent_pairs | 7 |
| divergence_cancelled_pull_request_runs | 7 |
| job_set_equal_pairs | 156 |
| workflow_version_equal_pairs | 156 |
| rule_duplicate_pairs | 140 |
| rule_suppressible_runner_minutes | 438.7 |
| confirmed_duplicate_pairs | 107 |
| confirmed_push_runs | 107 |
| confirmed_runner_minutes | 328.4 |
| critical_path_extra_minutes | 31.4 |
| pr_diff_unavailable_pairs | 1 |
| push_only_runs | 168 |
| push_only_runs_off_main | 133 |
| push_only_runner_minutes | 418.5 |
| push_runner_minutes_total | 912.5 |

## Candidate pairs

| push run | PR run | head SHA | verdict | rule | push | PR | lane diff |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 47368448938 | 47368461125 | 02d51a0178 | identical_tree | duplicate | success | success | 0 |
| 48132709134 | 48132721305 | 02fef3b0eb | identical_tree | duplicate | success | success | 0 |
| 47873340979 | 47873356692 | 075f775da6 | identical_tree | duplicate | success | success | 0 |
| 48086356176 | 48086363158 | 0c5fc94bad | equivalent_inputs | unique | success | cancelled | 5 |
| 46450453121 | 46450464504 | 0d18561d55 | identical_tree | duplicate | success | success | 0 |
| 46749639340 | 46749656860 | 0dd59204da | identical_tree | duplicate | success | success | 0 |
| 47356588555 | 47356599890 | 0f6901850a | identical_tree | duplicate | success | success | 0 |
| 47679404101 | 47679408328 | 112a350817 | identical_tree | duplicate | success | success | 0 |
| 47179513396 | 47179506085 | 1526c38d62 | identical_tree | duplicate | success | success | 0 |
| 46649744455 | 46649943164 | 1b6fa82a7a | identical_tree | duplicate | success | success | 0 |
| 46491585363 | 46491599884 | 21f019fce2 | identical_tree | duplicate | success | success | 0 |
| 46658608715 | 46658634489 | 223a2e4e4e | identical_tree | duplicate | failure | failure | 0 |
| 47351762636 | 47351775132 | 25fcb6d151 | identical_tree | duplicate | success | success | 0 |
| 46721376128 | 46721446034 | 29a55b13fb | identical_tree | duplicate | failure | failure | 0 |
| 46457275340 | 46457290773 | 2a0d0ce487 | equivalent_inputs | unique | success | success | 27 |
| 48284019623 | 48284032546 | 2cabd79d1d | identical_tree | duplicate | success | success | 0 |
| 48324191198 | 48324212087 | 2ce0001b0c | identical_tree | duplicate | success | success | 0 |
| 48015219993 | 48015226622 | 2d39772a29 | identical_tree | duplicate | success | success | 0 |
| 48089723995 | 48089740822 | 30e71e756f | identical_tree | duplicate | success | success | 0 |
| 47367721082 | 47367730717 | 339abe9a8b | identical_tree | duplicate | failure | failure | 0 |
| 47346091066 | 47346101052 | 33ae89d975 | identical_tree | duplicate | success | success | 0 |
| 47873876821 | 47873884911 | 36d61b7984 | identical_tree | duplicate | success | success | 0 |
| 48035866144 | 48035878391 | 3af2fd38cf | identical_tree | duplicate | failure | failure | 0 |
| 48321873048 | 48321892427 | 3c70fbf5ea | identical_tree | duplicate | success | success | 0 |
| 46420715300 | 46420724725 | 3cef7848ff | identical_tree | duplicate | success | success | 0 |
| 48247479736 | 48247490529 | 3dc624946d | identical_tree | duplicate | failure | failure | 0 |
| 48235662332 | 48235743533 | 3ee733737b | identical_tree | duplicate | success | success | 0 |
| 48271043967 | 48271054965 | 3fee6913e1 | identical_tree | duplicate | success | success | 0 |
| 48009720333 | 48009750525 | 40b3babccb | identical_tree | duplicate | failure | failure | 0 |
| 48035126491 | 48035139570 | 422f06cbfa | equivalent_inputs | unique | failure | failure | 4 |
| 48120103136 | 48120126921 | 43c1b35ffd | identical_tree | duplicate | success | success | 0 |
| 46710717234 | 46710735167 | 4519599897 | equivalent_inputs | unique | success | cancelled | 15 |
| 47345056454 | 47345065991 | 45cc772d67 | identical_tree | duplicate | success | success | 0 |
| 46439211250 | 46439219874 | 48fd47b5d0 | identical_tree | duplicate | success | success | 0 |
| 48327618095 | 48327632499 | 4acf2e9ce8 | identical_tree | duplicate | success | success | 0 |
| 47858080696 | 47858098328 | 4b8cbad39f | equivalent_inputs | unique | success | success | 41 |
| 46423892836 | 46423901459 | 53822dad4f | identical_tree | duplicate | success | success | 0 |
| 48135436137 | 48135449193 | 53adb304d7 | identical_tree | duplicate | success | success | 0 |
| 47907005175 | 47907021036 | 569503f61e | identical_tree | duplicate | success | success | 0 |
| 48049081243 | 48049087799 | 58bf0e5b35 | identical_tree | duplicate | failure | cancelled | 0 |
| 48048272712 | 48048280642 | 5927352ef3 | identical_tree | duplicate | failure | failure | 0 |
| 48293075041 | 48293089323 | 5bfa9fea63 | identical_tree | duplicate | failure | failure | 0 |
| 48131893036 | 48131936196 | 5d22815e24 | identical_tree | duplicate | failure | failure | 0 |
| 48035498315 | 48035507928 | 60e0ef5d69 | equivalent_inputs | unique | cancelled | cancelled | 4 |
| 48311835735 | 48311850125 | 637eb99af5 | identical_tree | duplicate | success | success | 0 |
| 47349530732 | 47349547003 | 63c1e54686 | identical_tree | duplicate | success | success | 0 |
| 48355998419 | 48356027566 | 67c0b16403 | identical_tree | duplicate | success | success | 0 |
| 48001425853 | 48001433226 | 6914407478 | equivalent_inputs | unique | success | success | 8 |
| 48002378146 | 48002383881 | 6d62fb305f | identical_tree | duplicate | success | success | 0 |
| 46426664242 | 46426675061 | 6ddd8f4c4f | identical_tree | duplicate | failure | failure | 0 |
| 48046659008 | 48046688942 | 705415c753 | identical_tree | duplicate | failure | failure | 0 |
| 48049457546 | 48049463133 | 738d5afc09 | identical_tree | duplicate | success | success | 0 |
| 48112349181 | 48112368938 | 73ac0cb151 | identical_tree | duplicate | success | success | 0 |
| 48083378834 | 48083396407 | 74fac50a24 | identical_tree | duplicate | failure | failure | 0 |
| 48042103506 | 48042119574 | 76c84a7fd5 | identical_tree | duplicate | success | success | 0 |
| 46500333000 | 46500341642 | 76e543f48f | identical_tree | duplicate | success | success | 0 |
| 46650766849 | 46650775594 | 784433f74c | identical_tree | duplicate | success | success | 0 |
| 48010194588 | 48010203839 | 7ac86dcae5 | identical_tree | duplicate | success | success | 0 |
| 48247971779 | 48247979747 | 7b29595661 | identical_tree | duplicate | success | success | 0 |
| 46504998295 | 46505039221 | 7c96fd69ba | identical_tree | duplicate | success | success | 0 |
| 47665469674 | 47665475047 | 7d6cd1539f | identical_tree | duplicate | failure | failure | 0 |
| 48050315737 | 48050325578 | 7dc780a14f | identical_tree | duplicate | success | success | 0 |
| 46484587771 | 46484633131 | 7f1055f177 | identical_tree | duplicate | success | success | 0 |
| 46729672925 | 46729684427 | 8172b9d3ca | identical_tree | duplicate | success | success | 0 |
| 47365987728 | 47366000747 | 826459279b | identical_tree | duplicate | success | success | 0 |
| 46435027945 | 46435073177 | 84ad745364 | identical_tree | duplicate | success | success | 0 |
| 47678567992 | 47678576246 | 852546dc10 | identical_tree | duplicate | success | success | 0 |
| 48024597607 | 48024646945 | 852629469b | identical_tree | duplicate | success | cancelled | 0 |
| 47677436062 | 47677441640 | 860054cbd0 | identical_tree | duplicate | success | success | 0 |
| 48036260256 | 48036267752 | 86ea46e6ab | identical_tree | duplicate | success | success | 0 |
| 46433208386 | 46433219285 | 86fc3b9a0f | identical_tree | duplicate | failure | failure | 0 |
| 47358229256 | 47358244011 | 8713fe9939 | identical_tree | duplicate | success | success | 0 |
| 46463600212 | 46463616851 | 871e515732 | identical_tree | duplicate | success | success | 0 |
| 47904859550 | 47904882400 | 8750fef6ac | identical_tree | duplicate | success | success | 0 |
| 46417708713 | 46417719057 | 884090b133 | identical_tree | duplicate | success | success | 0 |
| 48073007868 | 48073023998 | 8952df0331 | identical_tree | duplicate | success | success | 0 |
| 47674838323 | 47674842961 | 897e02e1be | identical_tree | duplicate | success | success | 0 |
| 48316773672 | 48316787343 | 8b509cdc2f | identical_tree | duplicate | success | success | 0 |
| 48000248123 | 48000277910 | 8c5e141896 | identical_tree | duplicate | success | success | 0 |
| 46415236930 | 46415246561 | 8e9640ed29 | identical_tree | duplicate | success | success | 0 |
| 46473870054 | 46473880978 | 8f765c2744 | identical_tree | duplicate | success | success | 0 |
| 46708072265 | 46708097624 | 93fbd7f839 | identical_tree | duplicate | failure | failure | 0 |
| 46429083309 | 46429097543 | 95a7eacf73 | identical_tree | duplicate | success | success | 0 |
| 48001128762 | 48001138229 | 96b3f30f2f | equivalent_inputs | unique | success | success | 8 |
| 46436554801 | 46436566826 | 97397709b3 | identical_tree | duplicate | failure | failure | 0 |
| 46659224440 | 46659233161 | 984accba25 | identical_tree | duplicate | success | success | 0 |
| 48058932409 | 48058941087 | 99c680d83f | identical_tree | duplicate | success | success | 0 |
| 48033593649 | 48033602077 | 9a172de4ba | identical_tree | duplicate | failure | failure | 0 |
| 48052130380 | 48052142219 | a0f52e8fef | identical_tree | duplicate | success | success | 0 |
| 48083067018 | 48083079730 | a2e552bfec | identical_tree | duplicate | failure | failure | 0 |
| 46744740094 | 46744750013 | a5b2ca0f9f | identical_tree | duplicate | success | success | 0 |
| 46489879033 | 46489923879 | a61341feda | identical_tree | duplicate | success | success | 0 |
| 46414752588 | 46414762642 | aa7ac9173a | identical_tree | duplicate | success | success | 0 |
| 46435903437 | 46435922374 | ab02bd82ae | identical_tree | duplicate | success | success | 0 |
| 48053348435 | 48053352498 | abef7c2d8b | identical_tree | duplicate | failure | failure | 0 |
| 48087456250 | 48087474059 | ac8d7824c5 | identical_tree | duplicate | success | success | 0 |
| 48258306004 | 48258316637 | ad1f1b9f73 | identical_tree | duplicate | success | success | 0 |
| 48083797499 | 48083813905 | b03fa4bbc8 | identical_tree | duplicate | failure | failure | 0 |
| 46734739790 | 46734753734 | b2550fa5d9 | identical_tree | duplicate | success | success | 0 |
| 48311350735 | 48311366612 | b3988a678f | identical_tree | duplicate | success | success | 0 |
| 46724635210 | 46724651381 | b39f0ee155 | identical_tree | duplicate | success | success | 0 |
| 48092956054 | 48092971343 | b51ed896c9 | identical_tree | duplicate | success | success | 0 |
| 48069959831 | 48070003125 | b52fe342b8 | identical_tree | duplicate | success | success | 0 |
| 47992099803 | 47992106575 | b55065bc11 | identical_tree | duplicate | failure | failure | 0 |
| 46724133962 | 46724141492 | b711153153 | equivalent_inputs | unique | success | success | 26 |
| 48295082113 | 48295097287 | b7a9dc67d7 | identical_tree | duplicate | success | success | 0 |
| 47675346961 | 47675350057 | b9097591ed | identical_tree | duplicate | success | cancelled | 0 |
| 47862164852 | 47862185712 | ba34fe69c0 | equivalent_inputs | unique | failure | failure | 41 |
| 47371261711 | 47371277877 | bb9520248b | identical_tree | duplicate | success | success | 0 |
| 47863928864 | 47863947950 | bb9bf6c14c | equivalent_inputs | unique | success | success | 44 |
| 46739799581 | 46739815604 | bbd69b130a | identical_tree | duplicate | success | success | 0 |
| 47677990447 | 47677995686 | bcc9dca4ac | identical_tree | duplicate | failure | failure | 0 |
| 48035653618 | 48035662163 | bdb2ab524e | identical_tree | duplicate | cancelled | cancelled | 0 |
| 48084211459 | 48084230348 | c001db5de5 | identical_tree | duplicate | failure | failure | 0 |
| 46497797407 | 46497808004 | c035c80302 | identical_tree | duplicate | success | success | 0 |
| 48034149947 | 48034156688 | c18ff2d063 | identical_tree | duplicate | success | success | 0 |
| 47992347957 | 47992353639 | c1a2f780a9 | identical_tree | duplicate | failure | failure | 0 |
| 47331669365 | 47331677790 | c1f36d3b4b | identical_tree | duplicate | success | success | 0 |
| 46448181779 | 46448195422 | c276e564bb | identical_tree | duplicate | success | success | 0 |
| 48048070013 | 48048077562 | c3c14424f9 | identical_tree | duplicate | success | success | 0 |
| 47906355216 | 47906378517 | c41083754f | identical_tree | duplicate | failure | failure | 0 |
| 48116747075 | 48116760862 | c6c2fed242 | identical_tree | duplicate | failure | failure | 0 |
| 48259743851 | 48259748087 | c790d287fa | identical_tree | duplicate | success | success | 0 |
| 48269840585 | 48269855924 | c7b4ae2da3 | identical_tree | duplicate | success | success | 0 |
| 47665660386 | 47665667385 | c874291f08 | identical_tree | duplicate | failure | failure | 0 |
| 48071687449 | 48071699227 | c890de05f6 | identical_tree | duplicate | success | success | 0 |
| 47664703620 | 47664738030 | ca4170ff65 | equivalent_inputs | unique | failure | failure | 20 |
| 48088434791 | 48088444551 | ca884f79f5 | identical_tree | duplicate | success | success | 0 |
| 48076345547 | 48076361430 | caf8f0a5e2 | identical_tree | duplicate | success | success | 0 |
| 47347333909 | 47347342563 | d2c3632de0 | identical_tree | duplicate | success | success | 0 |
| 48303425979 | 48303444289 | d40cbe627b | identical_tree | duplicate | success | success | 0 |
| 47678825393 | 47678830474 | d6529ab023 | identical_tree | duplicate | success | success | 0 |
| 48053676928 | 48053687009 | d66877bc14 | identical_tree | duplicate | success | success | 0 |
| 47334927050 | 47334936048 | d91495f011 | identical_tree | duplicate | success | success | 0 |
| 48048763956 | 48048772201 | da619672d5 | equivalent_inputs | unique | success | cancelled | 3 |
| 47318726229 | 47318732474 | db0cbf86d1 | identical_tree | duplicate | success | success | 0 |
| 47870416377 | 47870436276 | dbc1ab329b | identical_tree | duplicate | success | success | 0 |
| 47313902643 | 47313915103 | dc3f385bc3 | identical_tree | duplicate | success | success | 0 |
| 47344651347 | 47344661694 | de09c17720 | identical_tree | duplicate | failure | failure | 0 |
| 47992889437 | 47992896774 | e5f9fad38e | identical_tree | duplicate | success | success | 0 |
| 47354469376 | 47354479841 | eb0c299ff1 | identical_tree | duplicate | success | success | 0 |
| 47896379352 | 47896404488 | edc27ea46b | identical_tree | duplicate | failure | failure | 0 |
| 46413584676 | 46413613795 | ee96a4a496 | identical_tree | duplicate | success | success | 0 |
| 48118003933 | 48118017612 | ef71ae1c6c | identical_tree | duplicate | success | success | 0 |
| 48315825750 | 48315834405 | f1dd29a542 | identical_tree | duplicate | success | success | 0 |
| 48085090707 | 48085111470 | f31c33315b | identical_tree | duplicate | success | success | 0 |
| 46414115748 | 46414122693 | f3710ad7b3 | identical_tree | duplicate | success | success | 0 |
| 48127128470 | 48127148067 | f37b8727c3 | identical_tree | duplicate | success | success | 0 |
| 48132359717 | 48127148067 | f37b8727c3 | identical_tree | duplicate | success | success | 0 |
| 47893333921 | 47893352291 | f45d6a1f59 | identical_tree | duplicate | success | success | 0 |
| 48041744359 | 48041750278 | f54725d78e | identical_tree | duplicate | success | success | 0 |
| 47668694154 | 47668696169 | fb76079d88 | equivalent_inputs | unique | success | success | 11 |
| 48016812236 | 48016820490 | fbc7ca621d | identical_tree | duplicate | success | success | 0 |
| 48305449295 | 48305456421 | fd1903060e | identical_tree | duplicate | success | success | 0 |
| 47668072258 | 47668075896 | ffe786b538 | equivalent_inputs | unique | failure | cancelled | 11 |
| 47856149570 | 47856404758 | fffd72ddd5 | equivalent_inputs | unique | failure | failure | 39 |
