# Runtime data backup · 2026-11-16

这是「光屿 · Photo Harbor」本机运行数据的私有快照，来自 `photo-harbor/data/`。

## 快照内容

- 索引照片：235 张（全部可见，无 missing）
- 文件夹：1 个 —— `photos`（`C:\Users\Administrator\Pictures`）
- 标签：35 个
- 照片-标签关联：511 条
- 地点聚类：9 个
- 同组素材组：0 个（当前库中没有同内容不同尺寸的图片）
- 缩略图：235 张 JPEG
- 数据库：`data/photos.db`，SQLite `PRAGMA integrity_check` = ok
- 拍摄时间范围：2023-08-14 至 2026-11-02

## 恢复方式

1. 获取代码（`main` 分支）和本数据分支。
2. 把本分支的 `data/` 目录复制回应用根目录。
3. 启动 `启动光屿.bat`，原有标签、地点、评分和备注会恢复。

## 注意

- 本分支只包含**数据库和缩略图**，不包含 `C:\Users\Administrator\Pictures` 里的原始照片。
- 数据包含本机绝对路径和缩略图，仓库必须保持 Private。
- 该快照对应 2026-11-16 的库状态；之后的新标记不会自动出现在这里。
