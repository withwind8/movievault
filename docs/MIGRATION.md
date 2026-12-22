# 从旧脚本迁移到 MovieVault

如果你已经有旧版项目（电影目录下 `.movie_site/` 的多个 JSON + `posters/` 海报），迁移器可以一次性导入，避免重新抓取 1600+ 条记录。

## 迁移内容对应关系

| 旧文件 | 迁移到 | 说明 |
| --- | --- | --- |
| `.movie_site/parsed.json` | `local_files` 表 | 按 `file` 路径对齐，保留解析出的中英文片名/年份 |
| `.movie_site/all_ids.json` | `local_files.subject_id` | 提供 subject_id 映射 |
| `.movie_site/details.jsonl` | `movies` 表 | 评分/类型/国家/语言/导演等（优先于 all_ids） |
| `.movie_site/watched.json` | `watched` 表 + `movies` | 已看记录含我的评分/日期/短评 |
| `.movie_site/state.json` | `state` 表 | 指纹基线，让下次同步做真正的增量 |
| `posters/*.webp` | `{data_dir}/posters/` | 直接拷贝文件，不重新下载 |

## 执行迁移

### 本地

```bash
cd movie-vault
python -m pip install -r requirements.txt
cp config.example.yaml config.yaml
python -m app migrate --site "/path/to/your/movies/.movie_site"
```

输出示例：

```json
{
  "local_files": 209,
  "movies": 1751,
  "watched": 1594,
  "posters": 1745
}
```

### Docker 中

```bash
docker compose run --rm movievault \
  python -m app migrate --site /movies/.movie_site
```

（前提是旧 `.movie_site` 仍挂载在容器内 `/movies/.movie_site`，且旧海报在 `/movies/posters/`。）

## 迁移后校验

```bash
# 看统计
python -m app check

# 生成网页并打开确认
python -m app render

# 或启动服务后看 API
curl http://localhost:8080/api/status
```

计数应与旧网页一致（本地 ~209、已看 ~1594）。若数量异常，检查旧数据文件是否完整。

## 主从关系（重要）

- **迁移是一次性的**：导入后，日常更新完全由新服务接管，不再读写旧 `.movie_site/`。
- **迁移无损**：旧文件不会被删除或修改，可随时回退。
- **索引对齐**：旧项目曾因删除电影后 `i` 索引串位导致数据错位；迁移器以 `file` 路径为主键重建，彻底避免该问题。

## 迁移后第一次同步

迁移会继承旧的指纹基线。因此第一次 `sync` 应该是**几乎零网络**（只拉已看第 0 页比对）。如果你发现它重新下载了大量海报，说明 `poster_dir` 配置与迁移目标不一致，请检查 `storage.poster_dir`。

## 手工兜底条目

旧项目里「切肤之爱」「自杀俱乐部」曾靠手工 ID 修复。迁移后请确认 `config.yaml` 的 `douban.id_overrides` 已包含：

```yaml
id_overrides:
  "切肤之爱": "1302047"
  "自杀俱乐部": "3240436"
```

这样即使重新匹配也不会再错配。
