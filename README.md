# EduForge · 带私有教材记忆的零代码教育软件工厂

面向小学、初中、高中及考证各阶段学生的本地轻量教育软件工厂。基于 Python 3.12 标准库与零外部 CDN 单文件 HTML 技术构建，支持私有教材（PDF/DOCX/MD/TXT）解析切片、双通道零代码制课（直连 Gemini 或免 Key 协同 NotebookLM）、Riso 印刷风互动复习网页输出，以及一键构建可推送至 GitHub Pages 的多学段导航门户。

## 快速启动

1. 双击根目录下的 **`启动工厂.bat`**，或运行：
   ```powershell
   cd "D:\AI工作台\EduForge_教育软件工厂"
   python -m eduforge.server --port 8765
   ```
2. 浏览器将自动打开 `http://127.0.0.1:8765`。
3. 如需打包用于 GitHub Pages 或手机/平板访问，点击控制台底部 **“一键打包学习门户 (Build Site)”**，生成目录位于 `dist/`。

## 自动化测试

```powershell
cd "D:\AI工作台\EduForge_教育软件工厂"
python -m unittest discover -s tests -v
```
