# 平台核对与兼容性

**简体中文** · [English](references.en.md) · [返回首页](../README.md)

本次以宿主 CLI 0.180.0 和以下官方文档核对接口，账号资格、审批和实际投递另行验收。

- [插件打包](https://developers.openai.com/plugins/build/plugins) 与 [个人插件](https://help.openai.com/en/articles/20001256-plugins-in-chatgpt)。可移植包根 plugin.json，技能置于 skills 目录。本地保存 [Agent Plugins 1.0.0 Schema](https://agent-plugins.org/schemas/1.0.0/plugin.schema.json)，旧格式独立打包。
- [非交互执行](https://learn.chatgpt.com/docs/non-interactive-mode) 与 [权限配置](https://developers.openai.com/codex/permissions)。本机核对 codex --version、login status 和 exec --help。采用命名的受限文件配置，避免 workspace-write 默认的额外读取面。新会话、结构化 JSONL 和独立最终 JSON。升级后先 probe。
- [定时和事件](https://help.openai.com/en/articles/10291617-scheduled-tasks-in-chatgpt)、[GitHub](https://help.openai.com/en/articles/11145903-connecting-github-to-chatgpt)、[Google 应用](https://help.openai.com/en/articles/10408842-google-app-data-controls-faq)。支持的 PR 活动取决于宿主，不能预设一定有会话评论事件。Gmail 入站、账号审批与是否沿用原线程均需实测。原始接口核对阶段未创建或修改自动化。
- [Docs 条件写](https://developers.google.com/workspace/docs/api/reference/rest/v1/documents/batchUpdate)。使用 requiredRevisionId，错误或变动即重新对账。[Drive 授权](https://developers.google.com/workspace/drive/api/guides/api-specific-auth) 和 [文件元数据](https://developers.google.com/workspace/drive/api/reference/rest/v3/files)。drive.file 仅赋予应用特定对象的访问能力。[Drive 推送](https://developers.google.com/workspace/drive/api/guides/push) 需要通知接收端，单独推送不构成 Work 唤醒。
- [GitHub 评论](https://docs.github.com/en/rest/issues/comments) 和 [Gmail 发送](https://developers.google.com/workspace/gmail/api/guides/sending)。只实现普通 PR 会话评论和 Gmail API 发送。[MCP Events](https://developers.openai.com/plugins/build/mcp-events) 留作有资格且具备安全回调基础设施后的独立实验。
