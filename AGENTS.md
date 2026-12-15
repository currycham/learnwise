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

## 续接记录 · 2026-12-15

已将 `c0a26f7` 推送到 GitHub main，并用 `deploy/deploy.sh` 发布至 https://learnwise.waywise.tech 。首页星图、公开六项与个人三项及完整列表均已上线。一对一家教从学习页顶部进入，`app/coach.py` 管教学流程，`coaching` 表按账号和学习页保存，和闯关进度独立。发布前数据库与代码备份在服务器 `/srv/learnwise/backup/release-20261215-223822/`。

本地通过 `.venv/bin/python -m unittest discover -s tests -v`（28 项）、`node --test tests/test_learning_ui.cjs`、`node tests/browser_smoke.cjs`（桌面与手机尺寸、匿名和登录态）、`PYTHONPATH=. .venv/bin/python tests/review_user_flow.py`、`.venv/bin/python tests/smoke_server.py`，另检查了样例、依赖和部署脚本语法。用递归样例实测模型诊断、追问和讲解。服务器用临时库与模拟模型运行 `python -m unittest discover -s tests -p test_coach.py -v`（6 项通过）。

公网 HTTPS 已验证首页、公开列表、学习页、星图、关于、健康检查及匿名访问个人列表和家教的权限。服务 active/running，重启计数 0，数据库检查正常，核心文件校验值一致。没有使用真实用户做整套终测。后续观察实际题目质量、终测通过情况和每日 AI 用量。
