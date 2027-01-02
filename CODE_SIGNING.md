# 代码签名政策

栖座 QiZuo 的 Windows 发布版计划通过 [SignPath Foundation](https://signpath.org/) 为开源项目提供的免费代码签名服务签名。

- 签名只适用于由本仓库公开源码、经 GitHub Actions 自动构建的发布产物。
- 构建流程见 `.github/workflows/release.yml`：推送 `v*` 标签后在 GitHub 托管的 Windows 运行器上跑全套测试、打包并发布。
- 签名后的发布者将显示为 **SignPath Foundation**。
- 本地手动打包的 exe 不带签名，Windows SmartScreen 可能提示「未知发布者」，点「更多信息 → 仍要运行」即可；介意的话请从 Releases 下载签名版，或从源码自行打包验证。

项目维护者：ChangJiajia11。许可证：[MIT](LICENSE)。
