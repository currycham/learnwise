# LearnWise 开发交接

## 接手入口

从 README.md 的生成流程开始。app/jobs.py 管任务，app/pipeline.py 管生成，app/templates/ 和 static/ 管学习页与首页。

## 延续的产品决定

学习页支持预生成和预取，保留公开领域与个人进度的权限边界。首页知识星图独立展示；近期设计将公开领域和个人领域分别限为六个、三个，并提供完整列表。

## 验证

安装 requirements.txt 后运行 `python -m unittest discover -s tests -v` 和 `node --test tests/test_learning_ui.cjs`。布局变化按 README 的浏览器检查覆盖手机、桌面和登录态。

## 续接记录 · 2026-12-10

预取版已入库。首页星图与列表调整上次只验到本地，接手发布任务时先比较当前模板与远端，再复核个人列表权限。

开工先看当前分支、`git status --short` 和最近提交。完成一轮后更新本节，记下已验证的版本、命令、部署状态和待处理项。
