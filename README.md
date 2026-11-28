# 工作台许愿版（本地桌面版）

基于 Python 3.12 + SQLite + `pywebview`（Windows 原生 WebView2 窗口）的本机多角色 AI 工作台。

## 启动方式

- **桌面软件方式（推荐）**：双击文件夹内的 `工作台` 快捷方式或 `启动工作台.bat`，或执行：
  ```powershell
  python desktop.py
  ```
- **独立 HTTP 服务方式**（默认 `http://127.0.0.1:8765`）：
  ```powershell
  python app.py
  ```

## 核心特性

- **原生桌面窗口**：通过 `pywebview` 运行，无需打开浏览器，关闭窗口自动清理后台服务。
- **可视化模型与密钥管理**：内置 DeepSeek、通义千问、豆包、Kimi、智谱 GLM、硅基流动、OpenAI、Gemini、本地 Ollama 及自定义 OpenAI 兼容接口预设，支持一键测试连接。
- **双工作模式**：支持「直接对话」与「多角色协作（协调 → 执行 → 复核 → 汇报）」，支持运行中热调整成员模型、查看/导出 Markdown 报告、打开本地工作区目录及添加文本附件。
- **完整本地存储**：任务、消息、尝试记录、Token 用量与模型配置全部存储在本地 `workbench.db`。

## 运行测试

```powershell
python -m unittest discover -s tests -v
```
