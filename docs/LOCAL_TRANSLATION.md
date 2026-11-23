# 简体中文展示与离线翻译

FutureLens 默认显示简体中文。资讯卡片优先展示本地缓存的标题和摘要，标明机器译文、等待翻译、翻译未完成或原文语言暂未支持。官方链接、发布时间、来源和引用原文继续从原始记录读取。证据旁的机器译文供阅读，证据编号和核验仍以原文为准。

## 运行原理

`0010_translation_cache.py` 新增缓存表。资讯缓存键由原始资讯 ID、语言和标题与摘要的内容哈希组成。原文变化后，旧译文不会再命中。原样保留的记录与机器译文分别显示。分析、关系、情景和预测历史的附加中文文本以原文为键读取，已保存的分析、证据、快照、回测数据和结果都按原接口返回。后端响应里的稳定枚举和业务计算沿用原有定义。

独立工作进程扫描已提交的资讯和分析。抓取事务完成后才会进入待译批次，无需调用翻译才能保存资讯。相同原文内容命中缓存，用 `--retry-failed` 可单次重试失败记录。缓存记录含原文语言、处理状态、推理方式、内容哈希和写入时间。更新术语或校验规则时递增工作器版本，并用于新内容。已有译文继续命中缓存。显式复审失败条目时，缓存保留此前的失败状态、原因、方法和时间。

## Windows 本机部署

1. 在已有项目数据库中执行 `python -m alembic upgrade head`。本轮迁移目标为 `0010`。数据库和应用启动参数沿用项目根 README。
2. 将推理依赖装到项目内的独立目录。示例目录和命令从仓库根目录执行。

   ```powershell
   $translationRoot = Join-Path (Get-Location) '.artifacts/local-translation'
   uv pip install --target "$translationRoot/runtime" "onnxruntime==1.32.0" "sentencepiece==0.2.3" "opencc-python-reimplemented==0.1.7"
   ```

3. 从 [固定版本的 ONNX 模型文件](https://huggingface.co/Xenova/opus-mt-en-zh/tree/046f55aec303cdee3e0318604406d4df20f1e8ea) 下载 `config.json`、`vocab.json`、`source.spm`、`target.spm` 以及 `onnx/encoder_model_quantized.onnx`、`onnx/decoder_model_merged_quantized.onnx`，保持目录结构，放到 `$translationRoot/opus`。两份 ONNX 文件合计约 113 MB。模型卡注明英语到中文，采用 Apache 2.0 许可。本进程使用简体中文目标标记和 OpenCC 转换。ONNX Runtime 为 MIT，SentencePiece 为 Apache 2.0。推理及缓存写入均在本机执行。[Helsinki-NLP 模型卡与许可](https://huggingface.co/Helsinki-NLP/opus-mt-en-zh)

   | 文件 | SHA-256 |
   | --- | --- |
   | `decoder_model_merged_quantized.onnx` | `023be4f841f4c47cd65fffcbaa81c0d99d7f7e0138f7ba0e03fa220a4e688aff` |
   | `encoder_model_quantized.onnx` | `d3b7912bf6a9bd27e4c074c2df91d4ff3d5b4bc5f7f6c8d7cc9c805c98fbafee` |

4. 运行一次批次，或追加 `--interval 120` 每两分钟处理新资料。默认使用 4 个 CPU 线程。先安装上一步的独立依赖，确保 `DATABASE_URL` 指向要更新的数据库。

   ```powershell
   $env:PYTHONPATH = "$translationRoot/runtime"
   Set-Location backend
   ./.venv/Scripts/python.exe -m app.translate --model-dir "$translationRoot/opus" --limit 250
   ```

## 译文质量与边界

英文是当前支持的翻译语言，已经是中文的资料保留原样。工作进程保护公司、产品、金额、限定词、日期和百分比区间，逐项核对结果。模型遗漏标记时，最多用另一种标记试译一次，仍须核对全部标记，数值校验失败或译文不完整时保留原文。软件发布标题符合“项目名加版本号”时，使用“项目名加版本号 · 版本发布”的展示格式，保留官方项目名和版本号。译文供阅读参考，涉及精确数字、政策含义和结果判定时请核对原文。前端保留供应商、产品名与技术标识，便于查证和故障排查。

现有模型适配器提示词要求中文分析和原语言引用。接口照常接受既有格式，真实模型调用限额仍为 0。新增缓存也不回算概率或评分。
