# 3.0 开发前本地工作树盘点

2026-12-18，基线 df498b0 加本地变更。逐文件读取 497 个源码与配置文件，共 140099 行。排除依赖、缓存、运行数据、前端构建与第三方静态包。哈希对应当时的工作树。接口按 Python AST 中的路由装饰器提取，包含未挂载的定义。数据库只读读取表结构，省略用户内容、配置值和密钥。

## 本地 cache.db 的 38 张业务表

| 表名 | 字段 |
|---|---|
| activity_log | id, user_id, username, day, ts, feature, method, path |
| ai_material_price | date, series, value, note, updated_at |
| app_config | key, value, updated_at |
| blog_posts | post_id, group_id, author, title, ai_title, content_html, content_text, images, youdao, created_at, fetched_at |
| cache_entries | key, category, payload, fetched_at, ttl_seconds |
| chat_messages | id, user_id, username, session_id, title, seq, role, content, ts |
| daily_summary | id, generated_at, window_start, window_end, summary, feishu_count, blog_count, fenchuan_count |
| etf_meta | code, name, exchange, issuer, listed, index_key, updated_at |
| etf_share_daily | date, code, exchange, name, share_yi, close, nav, updated_at |
| factor_research_jobs | job_id, factor_names, universe, n_codes, n_stocks, n_days, panel_rows, status, error, created_at, finished_at, result_json, has_report, report_html |
| feishu_chats | chat_id, name, description, avatar, chat_type, updated_at, app_id |
| feishu_daily_summary | day, window_start, window_end, summary, msg_count, generated_at |
| feishu_messages | message_id, chat_id, chat_name, sender_id, sender_type, msg_type, content_text, content_raw, created_at, fetched_at, app_id, ocr_text, pushed, pushed_extra |
| industry_reports | info_code, industry_code, industry_name, title, org, rating, publish_date, updated_at |
| lianban_sentiment | date, zt_count, dt_count, zb_count, seal_rate, top_height, lb_count, ladder_counts, promotion, updated_at |
| lianban_stocks | date, code, name, lianban, industry, change_pct, price, amount, float_mv, turnover, fund, seal_first, seal_last, zhaban_times, zt_stat, concepts |
| lianban_zhaban | date, code, name, industry, change_pct |
| market_vol_daily | date, amount_yi, volume_yi, ratio, vs_prev_pct, sh_chg, updated_at |
| market_vol_intraday | ts, trade_date, amount_yi, volume_yi, ratio, vs_prev_pct, sh_chg |
| online_sessions | username, session_start, last_seen, duration_secs |
| predictions | id, date, code, name, predicted_at, buy_price, stop_price, target_price, target_pct, stop_pct, confidence, risk_level, strategy_name, pick_strategy, hit_strategies, verified, entry_price, actual_close, actual_change_pct, outcome, trigger_date, hold_days, bench_change_pct, verified_at, sector, window_return, mfe_pct, mae_pct, horizon_returns |
| qq_group_messages | message_id, group_id, user_id, sender, ts, msg_type, text, image_urls, images, ocr_status, ocr_texts, claimed_at, created_at, fetched_at, source, refined, ocr_raw, pushed |
| report_facts | info_code, fact_json, model, model_tier, prompt_version, text_hash, updated_at |
| research_pdfs | info_code, code, title, org, publish_date, chars, text, has_pdf, downloaded_at |
| scheduler_lock | name, owner, heartbeat |
| sector_boards | kind, name, node, change_pct, avg_pe, median_pe, avg_pb, pe_valid, turnover_rate, market_cap, amount, up_count, down_count, total, leader, leader_change, index_value, net_flow, updated_at |
| sector_constituents | kind, board, code, name, price, change_pct, turnover_rate, turnover, pe, pb, market_cap, updated_at |
| sector_metric_history | kind, name, date, change_pct, turnover_rate, amount, market_cap, net_flow, amount_share, crowding, approx |
| sentiment_snapshots | date, subject, object, pos, neg, neu, samples, updated_at |
| stock_capital_flow | code, date, main_net, small_net, mid_net, big_net, main_pct, updated_at |
| stock_kline | code, period, date, open, close, high, low, volume, change_pct |
| stock_meta | code, name, exchange, price, change_pct, change_val, updated_at |
| stock_quote | code, name, exchange, price, change_pct, change, open, high, low, pre_close, volume, turnover, turnover_rate, pe, pb, market_cap, updated_at |
| stock_reports | info_code, code, title, org, rating, rating_change, publish_date, target_price, eps_this, pe_this, eps_next, pe_next, eps_next2, pe_next2, updated_at |
| trend_predictions | id, date, kind, code, name, direction, confidence, strength, horizon_days, outlook_1d, outlook_3d, outlook_5d, key_signals, levels, narrative, benchmark, predicted_at, verified, entry_price, actual_close, actual_return_pct, bench_change_pct, outcome, verified_at, dim_scores, outlook_2d, path |
| tw_monthly_revenue | stock_no, ym, name, tag, revenue_mn, mom_pct, yoy_pct, updated_at |
| watchlist | user_id, code, name, notes, tags, color, cost_price, shares, added_at |
| watchlist_verifications | id, user_id, period_days, start_date, end_date, total_return, results, created_at |

## 380 个接口定义

| 模块 | 方法 | 路径 | 处理函数 |
|---|---|---|---|
| add_signal | GET | `/api/add-signal` | get_add_signals |
| admin | GET | `/api/admin/overview` | admin_overview |
| admin | GET | `/api/admin/users` | admin_users |
| admin | GET | `/api/admin/admins` | admin_list |
| admin | POST | `/api/admin/admins` | admin_add |
| admin | DELETE | `/api/admin/admins/{username}` | admin_remove |
| admin | POST | `/api/admin/users/{user_id}/admin` | admin_set_user_admin |
| admin | GET | `/api/admin/users/{user_id}/watchlist` | admin_user_watchlist |
| admin | GET | `/api/admin/users/{user_id}/chats` | admin_user_chats |
| admin | GET | `/api/admin/chats` | admin_chats |
| admin | GET | `/api/admin/chats/{session_id}` | admin_chat_messages |
| admin | GET | `/api/admin/activity` | admin_activity |
| admin | POST | `/api/admin/research/analyze` | admin_research_analyze |
| admin | GET | `/api/admin/research/jobs` | admin_research_jobs |
| admin | POST | `/api/admin/research/cancel/{slug}` | admin_research_cancel |
| admin | DELETE | `/api/admin/research/queue/{slug}` | admin_research_dequeue |
| admin | POST | `/api/admin/research/queue/{slug}/move` | admin_research_queue_move |
| admin | DELETE | `/api/admin/research/jobs/{slug}` | admin_research_delete |
| admin | GET | `/api/admin/research/daily-keywords` | admin_daily_keywords |
| admin | POST | `/api/admin/research/daily-keywords` | admin_daily_keywords_add |
| admin | POST | `/api/admin/research/daily-keywords/include-all` | admin_daily_keywords_include_all |
| admin | DELETE | `/api/admin/research/daily-keywords/{keyword}` | admin_daily_keywords_remove |
| admin | POST | `/api/admin/ai-picks/refresh` | admin_ai_picks_refresh |
| admin | GET | `/api/admin/ai-picks/status` | admin_ai_picks_status |
| admin | GET | `/api/admin/ai-picks/history` | admin_ai_picks_history |
| admin | POST | `/api/admin/heartbeat` | admin_heartbeat |
| admin | GET | `/api/admin/presence` | admin_presence |
| admin | GET | `/api/admin/query-distribution` | admin_query_distribution |
| admin | GET | `/api/admin/tokens` | admin_tokens |
| ai_materials | GET | `/api/ai-materials/overview` | get_overview |
| ai_materials | POST | `/api/ai-materials/refresh` | refresh |
| ai_materials | GET | `/api/ai-materials/status` | get_status |
| ai_picks | GET | `/api/ai-picks/strategies` | list_strategies |
| ai_picks | GET | `/api/ai-picks/daily` | get_daily_picks |
| ai_picks | POST | `/api/ai-picks/refresh` | refresh_picks |
| ai_picks | GET | `/api/ai-picks/status` | get_status |
| ai_picks | POST | `/api/ai-picks/prewarm` | prewarm_market |
| ai_picks | GET | `/api/ai-picks/history` | get_history |
| ai_picks | GET | `/api/ai-picks/history-date/{date_key}` | get_history_date |
| ai_picks | GET | `/api/ai-picks/range` | get_range_picks |
| ai_replay | POST | `/api/ai-picks/backtest` | submit_backtest |
| ai_replay | GET | `/api/ai-picks/backtest/{job_id}` | get_backtest |
| alert | GET | `/api/alerts/` | list_alerts |
| alert | POST | `/api/alerts/` | create_alert |
| alert | DELETE | `/api/alerts/{rule_id}` | delete_alert |
| alert | PUT | `/api/alerts/{rule_id}/enable` | toggle_alert |
| alert | POST | `/api/alerts/check` | check_alerts |
| alert | GET | `/api/alerts/notifications` | list_notifications |
| alert | POST | `/api/alerts/notifications/read` | mark_notifications_read |
| android | POST | `/api/android/refresh` | refresh_android_apk |
| android | GET | `/api/android/version` | android_version |
| auth | POST | `/api/auth/register` | register |
| auth | POST | `/api/auth/token` | login_for_access_token |
| auth | GET | `/api/auth/me` | read_users_me |
| backtest | POST | `/api/backtest/run` | submit_backtest |
| backtest | GET | `/api/backtest/report/{job_id}` | download_report |
| backtest | GET | `/api/backtest/{job_id}` | get_backtest_result |
| backtest | GET | `/api/backtest/` | list_jobs |
| blog | GET | `/api/xingqiu/posts` | list_posts |
| blog | GET | `/api/xingqiu/posts/{post_id}` | get_post |
| blog | GET | `/api/xingqiu/image` | proxy_image |
| blog | POST | `/api/xingqiu/refresh` | refresh |
| blog | POST | `/api/xingqiu/backfill` | backfill |
| blog | GET | `/api/xingqiu/institution-winrate` | institution_winrate |
| blog | GET | `/api/xingqiu/status` | status |
| blog | GET | `/api/xingqiu/config` | get_config |
| blog | PUT | `/api/xingqiu/config` | set_config |
| blog | POST | `/api/xingqiu/qr/start` | qr_start |
| blog | GET | `/api/xingqiu/qr/poll` | qr_poll |
| blog | POST | `/api/xingqiu/qr/cancel` | qr_cancel |
| capital_flow | GET | `/api/capital/margin/{code}` | get_margin_trading |
| capital_flow | GET | `/api/capital/block_trade/{code}` | get_block_trades |
| capital_flow | GET | `/api/capital/holder_count/{code}` | get_holder_count |
| capital_flow | GET | `/api/capital/dividend/{code}` | get_dividends |
| capital_flow | GET | `/api/capital/funds_minute/{code}` | get_funds_minute |
| capital_flow | GET | `/api/capital/funds_120d/{code}` | get_funds_120d |
| capital_flow | GET | `/api/capital/summary/{code}` | get_capital_summary |
| capital_flow | GET | `/api/capital/mainforce/{code}` | get_mainforce |
| capital_flow | GET | `/api/capital/darkflow/{code}` | get_darkflow |
| capital_flow | GET | `/api/capital/flow4/{code}` | get_flow4 |
| chat | POST | `/api/chat/stream` | chat_stream_endpoint |
| daily_summary | POST | `/api/daily-summary/refresh` | refresh |
| daily_summary | GET | `/api/daily-summary/refresh/status` | refresh_status |
| daily_summary | GET | `/api/daily-summary/list` | list_summaries |
| daily_summary | GET | `/api/daily-summary` | get_summary |
| factor_research | GET | `/api/factor-research/factors` | list_factors |
| factor_research | POST | `/api/factor-research/run` | submit_research |
| factor_research | GET | `/api/factor-research/report/{job_id}` | get_report |
| factor_research | GET | `/api/factor-research/history` | list_history |
| factor_research | GET | `/api/factor-research/{job_id}` | get_job |
| feishu | GET | `/api/feishu/auth-url` | get_auth_url |
| feishu | GET | `/api/feishu/callback` | oauth_callback |
| feishu | GET | `/api/feishu/chats` | list_chats |
| feishu | GET | `/api/feishu/groups` | list_groups |
| feishu | PUT | `/api/feishu/groups/prefs` | set_group_prefs |
| feishu | GET | `/api/feishu/messages` | list_messages |
| feishu | POST | `/api/feishu/refresh` | refresh |
| feishu | POST | `/api/feishu/ocr-backfill` | ocr_backfill |
| feishu | GET | `/api/feishu/diagnose` | diagnose |
| feishu | GET | `/api/feishu/summary` | get_summary |
| feishu | GET | `/api/feishu/summary/list` | list_summaries |
| feishu | POST | `/api/feishu/summary/refresh` | refresh_summary |
| feishu | GET | `/api/feishu/summary/refresh/status` | summary_refresh_status |
| feishu | GET | `/api/feishu/status` | status |
| feishu | GET | `/api/feishu/config` | get_config |
| feishu | PUT | `/api/feishu/config` | set_config |
| feishu | GET | `/api/feishu/apps` | list_apps |
| feishu | POST | `/api/feishu/apps` | create_app |
| feishu | PUT | `/api/feishu/apps/{app_id}` | update_app |
| feishu | DELETE | `/api/feishu/apps/{app_id}` | delete_app |
| feishu | POST | `/api/feishu/apps/{app_id}/crawl` | crawl_app |
| fenchuan | GET | `/api/fenchuan/posts` | list_posts |
| fenchuan | POST | `/api/fenchuan/refresh` | refresh |
| fenchuan | GET | `/api/fenchuan/status` | status |
| fenchuan | GET | `/api/fenchuan/config` | get_config |
| fenchuan | POST | `/api/fenchuan/login` | qr_login |
| fenchuan | GET | `/api/fenchuan/login/status` | login_status |
| fenchuan | POST | `/api/fenchuan/qr/start` | qr_start |
| fenchuan | GET | `/api/fenchuan/qr/poll` | qr_poll |
| fenchuan | PUT | `/api/fenchuan/config` | set_config |
| home | GET | `/api/home/gainers` | get_gainers |
| home | GET | `/api/home/speed/stocks` | get_speed_stocks |
| home | GET | `/api/home/volume-risk` | get_volume_risk |
| home | GET | `/api/home/board-speed` | get_board_speed |
| home | GET | `/api/home/board-gainers` | get_board_gainers |
| home | GET | `/api/home/margin` | get_margin |
| home | GET | `/api/home/review` | get_review |
| home | GET | `/api/home/fresh-buy` | fresh_buy |
| home | GET | `/api/home/market-volume-risk` | get_market_volume_risk |
| home | GET | `/api/home/market-volume-history` | get_market_volume_history |
| home | POST | `/api/home/market-volume-history/refresh` | refresh_market_volume_history |
| home | GET | `/api/home/macro-timeline` | macro_timeline |
| lianban | GET | `/api/lianban/overview` | overview |
| lianban | GET | `/api/lianban/sectors` | sectors |
| lianban | GET | `/api/lianban/ai-brief` | ai_brief |
| lianban | GET | `/api/lianban/sentiment` | sentiment |
| lianban | GET | `/api/lianban/dates` | dates |
| lianban | POST | `/api/lianban/archive` | archive |
| llm_stats | GET | `/api/llm-stats/` | get_stats |
| llm_stats | DELETE | `/api/llm-stats/` | reset_stats |
| llm_stats | GET | `/api/llm-stats/config` | get_llm_config |
| llm_stats | PUT | `/api/llm-stats/config` | update_llm_config |
| market | GET | `/api/market/history` | get_history |
| market | GET | `/api/market/bars/{symbol}` | get_bars |
| market | POST | `/api/market/download` | download_data |
| market | GET | `/api/market/symbols` | list_symbols |
| market | GET | `/api/market/meta/names` | get_stock_names |
| market | POST | `/api/market/prefetch-intraday` | prefetch_intraday |
| market | GET | `/api/market/intraday/{symbol}` | get_intraday |
| market | GET | `/api/market/search/{query}` | search_symbols |
| market | GET | `/api/market/datasource-status` | datasource_status |
| market | GET | `/api/market/quote/{code}` | get_quote |
| market | GET | `/api/market/kline/{code}` | get_kline |
| market | POST | `/api/market/kline-batch` | kline_batch |
| market | GET | `/api/market/minute/{code}` | get_minute |
| market | POST | `/api/market/minute-batch` | minute_batch |
| market | POST | `/api/market/fund-flow` | get_fund_flow |
| market | GET | `/api/market/all-stocks` | get_all_stocks |
| market | GET | `/api/market/indices` | get_market_indices |
| market | GET | `/api/market/breadth` | get_market_breadth |
| market | GET | `/api/market/distribution` | get_market_distribution |
| market | GET | `/api/market/turnover` | get_market_turnover |
| market | GET | `/api/market/limit-pool` | get_limit_pool |
| market | GET | `/api/market/hsgt` | get_hsgt |
| market | GET | `/api/market/movers` | get_market_movers |
| market | WEBSOCKET | `/api/market/ws` | market_ws |
| market | GET | `/api/market/search-global` | search_global |
| market_overview | GET | `/api/market-overview` | get_overview |
| market_overview | GET | `/api/market-overview/ai-brief` | ai_brief |
| morning | GET | `/api/morning/history` | morning_history |
| morning | GET | `/api/morning/summary` | morning_summary |
| morning | POST | `/api/morning/push` | morning_push |
| national_team | GET | `/api/national-team/etf-flow` | get_etf_flow |
| national_team | GET | `/api/national-team/etf-flow/holdings` | get_etf_holdings |
| national_team | GET | `/api/national-team/etf-flow/index-kline` | get_index_kline |
| national_team | POST | `/api/national-team/etf-flow/refresh` | refresh_etf_flow |
| national_team | GET | `/api/national-team/overview` | get_overview |
| national_team | POST | `/api/national-team/overview/refresh` | refresh_overview |
| national_team | GET | `/api/national-team/status` | get_status |
| news | GET | `/api/news/flash` | get_flash_news |
| news | GET | `/api/news/cls` | get_cls_telegraph |
| news | GET | `/api/news/cls/search` | search_cls_telegraph |
| news | GET | `/api/news/cls/summary` | summarize_cls_telegraph |
| news | GET | `/api/news/market` | get_market_news |
| news | GET | `/api/news/sentiment` | get_market_sentiment |
| news | GET | `/api/news/stock/{symbol}` | get_stock_news |
| news | POST | `/api/news/ai-summary` | ai_news_summary |
| news | POST | `/api/news/watchlist` | get_watchlist_news |
| notification | GET | `/api/notification/settings` | get_settings |
| notification | PUT | `/api/notification/settings` | update_settings |
| notification | POST | `/api/notification/test` | test_notification |
| overheat | GET | `/api/overheat` | get_overheat |
| oversold | GET | `/api/oversold` | get_oversold |
| predictions | GET | `/api/predictions/` | list_predictions |
| predictions | GET | `/api/predictions/stats` | get_stats |
| predictions | GET | `/api/predictions/recent-winrate` | get_recent_winrate |
| predictions | GET | `/api/predictions/strategy-winrate` | get_strategy_winrate |
| predictions | GET | `/api/predictions/strategy-winrate/breakdown` | get_strategies_breakdown |
| predictions | GET | `/api/predictions/verify/status` | verify_status |
| predictions | GET | `/api/predictions/{pred_id}/detail` | prediction_detail |
| predictions | POST | `/api/predictions/verify` | trigger_verify |
| predictions | POST | `/api/predictions/backfill-strategies` | backfill_strategies |
| predictions | DELETE | `/api/predictions/` | delete_predictions |
| price_surge | GET | `/api/price-surge/signals` | get_signals |
| price_surge | GET | `/api/price-surge/analysis` | get_analysis |
| price_surge | GET | `/api/price-surge/dates` | list_dates |
| price_surge | GET | `/api/price-surge/history` | get_history |
| price_surge | GET | `/api/price-surge/timeline` | get_timeline |
| price_surge | GET | `/api/price-surge/theme-timeline` | theme_timeline |
| price_surge | GET | `/api/price-surge/refresh` | refresh_analysis |
| price_surge | POST | `/api/price-surge/backfill` | backfill |
| price_surge | POST | `/api/price-surge/archive` | archive_now |
| push | GET | `/api/push/status` | push_status |
| push | GET | `/api/push/config` | get_config |
| push | PUT | `/api/push/config` | set_config |
| push | POST | `/api/push/test` | send_test |
| qq_group | POST | `/api/qq/webhook` | qq_webhook |
| qq_group | GET | `/api/qq/messages` | list_messages |
| qq_group | GET | `/api/qq/status` | qq_status |
| qq_group | GET | `/api/qq/napcat/qr` | napcat_login_qr |
| qq_group | GET | `/api/qq/groups` | list_groups |
| qq_group | POST | `/api/qq/backfill` | backfill_history |
| qq_group | GET | `/api/qq/config` | get_config |
| qq_group | PUT | `/api/qq/config` | set_config |
| quant_pipeline | GET | `/api/quant/status` | get_status |
| quant_pipeline | GET | `/api/quant/candidates` | get_candidates |
| quant_pipeline | GET | `/api/quant/report` | get_report |
| quant_pipeline | GET | `/api/quant/history` | get_history |
| quant_pipeline | POST | `/api/quant/run` | trigger_run |
| quant_pipeline | GET | `/api/quant/paper/summary` | paper_summary |
| quant_pipeline | GET | `/api/quant/paper/trades` | paper_trades |
| quant_pipeline | GET | `/api/quant/paper/history` | paper_history |
| quant_pipeline | POST | `/api/quant/paper/start` | paper_start |
| quant_pipeline | POST | `/api/quant/paper/stop` | paper_stop |
| quant_pipeline | POST | `/api/quant/paper/reset` | paper_reset |
| quant_pipeline | POST | `/api/quant/paper/step` | paper_step |
| quant_pipeline | GET | `/api/quant/paper/market` | paper_market |
| quant_pipeline | GET | `/api/quant/strategy` | get_strategy |
| quant_pipeline | POST | `/api/quant/replay` | submit_replay |
| quant_pipeline | GET | `/api/quant/replay/{job_id}` | get_replay |
| quarterly | GET | `/api/quarterly/calendar` | get_calendar |
| quarterly | POST | `/api/quarterly/calendar/refresh` | refresh_calendar |
| quarterly | GET | `/api/quarterly/notice/{code}` | forecast_notice |
| quarterly | GET | `/api/quarterly/preincrease` | get_preincrease |
| quarterly | POST | `/api/quarterly/preincrease/refresh` | refresh_preincrease |
| quarterly | GET | `/api/quarterly/preloss` | get_preloss |
| quarterly | POST | `/api/quarterly/preloss/refresh` | refresh_preloss |
| quarterly | GET | `/api/quarterly/jegap` | get_jegap |
| quarterly | POST | `/api/quarterly/jegap/refresh` | refresh_jegap |
| quarterly | GET | `/api/quarterly/clue-log` | get_clue_log |
| quarterly | GET | `/api/quarterly/jegap/status` | jegap_status |
| research | GET | `/api/research/reports/{code}` | get_reports |
| research | GET | `/api/research/summary/{code}` | get_report_summary |
| research | GET | `/api/research/blog-mentions/{code}` | get_stock_blog_mentions |
| research | GET | `/api/research/thesis/{code}` | get_stock_thesis |
| research | POST | `/api/research/sync-reports` | trigger_report_sync |
| research | GET | `/api/research/sync-status` | report_sync_status |
| research | GET | `/api/research/map-cache-stats` | map_cache_stats |
| research | GET | `/api/research/all-reports` | list_all_reports |
| research | GET | `/api/research/pdf/{info_code}` | get_pdf_url |
| research | GET | `/api/research/consensus/{code}` | get_consensus |
| research | GET | `/api/research/valuation/{code}` | get_valuation |
| research | GET | `/api/research/topics` | get_preset_topics |
| research | GET | `/api/research/topic/{topic_id}` | get_topic_detail |
| research | GET | `/api/research/concept/{concept_name}` | get_concept_stocks |
| research | GET | `/api/research/ai-suggest-stocks` | suggest_stocks |
| research | GET | `/api/research/sectors` | get_all_sectors |
| research | GET | `/api/research/sector-stocks/{sector_name}` | get_sector_stocks |
| research | GET | `/api/research/stocks/quotes` | get_stock_quotes |
| research | POST | `/api/research/analyze` | start_analysis |
| research | GET | `/api/research/analysis/{topic_id}` | get_analysis_result |
| research | GET | `/api/research/analysis-status/{topic_id}` | get_analysis_status |
| research | POST | `/api/research/keyword-analyze` | keyword_analyze |
| research | GET | `/api/research/daily-keywords` | get_daily_keywords |
| research | GET | `/api/research/keyword-status/{slug}` | keyword_status |
| research | GET | `/api/research/saved-reports` | saved_reports |
| research | DELETE | `/api/research/saved-report/{slug}` | delete_saved_report |
| research | PATCH | `/api/research/saved-report/{slug}` | rename_saved_report |
| research | GET | `/api/research/report-text/{info_code}` | report_text |
| research | GET | `/api/research/report-pdf/{info_code}` | report_pdf |
| research | GET | `/api/research/library` | research_library |
| research | GET | `/api/research/library/stats` | research_library_stats |
| review | GET | `/api/review/history` | review_history |
| review | GET | `/api/review/summary` | review_summary |
| review | POST | `/api/review/push` | review_push |
| screener | POST | `/api/screener/run` | screen_stocks |
| screener | POST | `/api/screener/run-strategy/{strategy_key}` | run_named_strategy |
| screener | GET | `/api/screener/strategies` | get_strategies |
| screener | POST | `/api/screener/ai-generate` | ai_generate_strategy |
| screener | GET | `/api/screener/summary` | get_summary |
| screener | POST | `/api/screener/summary/run` | run_summary |
| screener | GET | `/api/screener/factors` | list_factors |
| sector | GET | `/api/sector/industry` | get_industry_boards |
| sector | GET | `/api/sector/industry/{name}` | get_industry_stocks |
| sector | GET | `/api/sector/concept` | get_concept_boards |
| sector | GET | `/api/sector/concept/{name}` | get_concept_stocks |
| sector | GET | `/api/sector/fund-flow` | get_fund_flow |
| sector | GET | `/api/sector/industry-summary` | industry_summary |
| sector | GET | `/api/sector/concept-summary` | concept_summary |
| sector | GET | `/api/sector/crowding` | get_crowding |
| sector | GET | `/api/sector/crowding-trend` | get_crowding_trend |
| sector | GET | `/api/sector/crowding-trend-batch` | get_crowding_trend_batch |
| sector | GET | `/api/sector/crowding-insight` | get_crowding_insight |
| sector_leaders | GET | `/api/sector-leaders` | get_sector_leaders |
| sentiment_monitor | GET | `/api/sentiment-monitor/objects` | list_objects |
| sentiment_monitor | GET | `/api/sentiment-monitor/overview` | get_overview |
| sentiment_monitor | GET | `/api/sentiment-monitor/history` | get_history |
| sentiment_monitor | GET | `/api/sentiment-monitor/ai-relation` | ai_relation |
| sentiment_monitor | GET | `/api/sentiment-monitor/status` | get_status |
| sentiment_monitor | POST | `/api/sentiment-monitor/run` | trigger_run |
| signal_hub | GET | `/api/signal/hot_stocks` | get_hot_stocks |
| signal_hub | GET | `/api/signal/northbound` | get_northbound |
| signal_hub | GET | `/api/signal/concepts/{code}` | get_concepts |
| signal_hub | GET | `/api/signal/dragon_board/{code}` | get_dragon_board |
| signal_hub | GET | `/api/signal/dragon_board_all` | get_dragon_board_all |
| signal_hub | GET | `/api/signal/unlock/{code}` | get_unlock |
| signal_hub | GET | `/api/signal/unlock_upcoming` | get_unlock_upcoming |
| signal_hub | GET | `/api/signal/industry_rank` | get_industry_rank |
| signal_hub | GET | `/api/signal/summary` | get_signal_summary |
| signal_push | POST | `/api/signal-push/test` | test_push |
| stock_analysis | GET | `/api/stock-analysis/history` | get_history |
| stock_analysis | GET | `/api/stock-analysis/{symbol}/overview` | get_overview |
| stock_analysis | GET | `/api/stock-analysis/{symbol}/technical` | get_technical |
| stock_analysis | GET | `/api/stock-analysis/{symbol}/momentum` | get_momentum |
| stock_analysis | GET | `/api/stock-analysis/{symbol}/fundamental` | get_fundamental |
| stock_analysis | POST | `/api/stock-analysis/{symbol}/ai` | ai_analysis |
| stock_analysis | GET | `/api/stock-analysis/{symbol}/profile` | get_profile |
| stock_analysis | GET | `/api/stock-analysis/{symbol}/onepager` | get_onepager |
| stock_compare | POST | `/api/stock-compare` | compare |
| stock_data | GET | `/api/stock/search` | search_stocks |
| stock_data | GET | `/api/stock/quote/{code}` | get_stock_quote |
| stock_data | GET | `/api/stock/kline/{code}` | get_kline |
| stock_data | GET | `/api/stock/detail/{code}` | get_stock_detail |
| stock_data | GET | `/api/stock/market-summary` | get_market_summary |
| strategy | GET | `/api/strategy/` | list_strategies |
| strategy | GET | `/api/strategy/{name}` | get_strategy |
| strategy_editor | GET | `/api/editor/templates` | list_templates |
| strategy_editor | GET | `/api/editor/templates/{template_id}` | get_template |
| strategy_editor | GET | `/api/editor/strategies` | list_custom_strategies |
| strategy_editor | GET | `/api/editor/strategies/{filename}` | get_strategy |
| strategy_editor | POST | `/api/editor/strategies` | save_strategy |
| strategy_editor | DELETE | `/api/editor/strategies/{filename}` | delete_strategy |
| strategy_editor | POST | `/api/editor/generate` | generate_strategy |
| system | GET | `/api/system/health` | health |
| system | GET | `/api/system/info` | info |
| trend | GET | `/api/trend/forecast` | get_forecast |
| trend | GET | `/api/trend/forecast/{kind}/{code}` | get_forecast_detail |
| trend | GET | `/api/trend/bars/{kind}/{code}` | get_trend_bars |
| trend | GET | `/api/trend/accuracy` | get_accuracy |
| trend | GET | `/api/trend/history` | get_history |
| trend | POST | `/api/trend/verify` | trigger_verify |
| trend | GET | `/api/trend/verify/status` | verify_status |
| us_map | GET | `/api/us-map/sectors` | get_us_sectors |
| us_map | GET | `/api/us-map/stocks` | get_us_stock_leaders |
| us_map | GET | `/api/us-map/mapping` | get_mapping |
| us_map | GET | `/api/us-map/ai-insight` | get_ai_insight |
| watchlist | GET | `/api/watchlist/` | get_watchlist |
| watchlist | GET | `/api/watchlist/overview` | get_watchlist_overview |
| watchlist | POST | `/api/watchlist/` | add_to_watchlist |
| watchlist | DELETE | `/api/watchlist/{code}` | remove_from_watchlist |
| watchlist | PUT | `/api/watchlist/{code}/notes` | update_notes |
| watchlist | GET | `/api/watchlist/tags` | list_tags |
| watchlist | PUT | `/api/watchlist/{code}/tags` | set_tags |
| watchlist | PUT | `/api/watchlist/{code}/color` | set_color |
| watchlist | PUT | `/api/watchlist/{code}/holding` | set_holding |
| watchlist | POST | `/api/watchlist/batch` | batch_add |
| watchlist | DELETE | `/api/watchlist/` | clear_watchlist |
| watchlist | POST | `/api/watchlist/ai-diagnose` | ai_diagnose |
| watchlist | POST | `/api/watchlist/ai-group` | ai_group |
| watchlist | GET | `/api/watchlist/verifications` | list_verifications |
| watchlist | POST | `/api/watchlist/verifications` | create_verification |
| watchlist | DELETE | `/api/watchlist/verifications/{vid}` | delete_verification |
| yaml_strategy | GET | `/api/yaml-strategy/list` | get_list |
| yaml_strategy | GET | `/api/yaml-strategy/template` | get_template |
| yaml_strategy | GET | `/api/yaml-strategy/{name}` | get_strategy |
| yaml_strategy | POST | `/api/yaml-strategy/` | create_strategy |
| yaml_strategy | PUT | `/api/yaml-strategy/{name}` | update_strategy |
| yaml_strategy | DELETE | `/api/yaml-strategy/{name}` | delete_strategy |
| yaml_strategy | POST | `/api/yaml-strategy/generate` | generate_from_description |
| yaml_strategy | POST | `/api/yaml-strategy/analyze` | analyze_symbol |

## 源文件

| 路径 | 行数 | SHA256 前 12 位 |
|---|---:|---|
| `.github/workflows/android.yml` | 98 | 53fe5de3ea97 |
| `_check.py` | 43 | 012d52c07669 |
| `_deploy_full.py` | 221 | 3e023f2249ce |
| `_final_check.py` | 63 | 63dcda3def12 |
| `_list_files.py` | 54 | bd2d1c3986df |
| `_lithium_run.py` | 21 | 59eaa7daee5c |
| `_restart_verify.py` | 22 | c9bac1850beb |
| `_retry_long.py` | 80 | e21a062e93df |
| `_ssh_connect.py` | 94 | b97a3bd68909 |
| `_verify_mlcc.py` | 57 | dcb593e945cd |
| `_wait_and_check.py` | 78 | 1f6ce2340bc7 |
| `config/default.yaml` | 58 | ad5f00b5b527 |
| `deploy/deploy.sh` | 242 | 97e2c601ec56 |
| `deploy/deploy_centos.sh` | 396 | d25d4abcbdf7 |
| `deploy/deploy_centos_simple.sh` | 192 | 9b9ce82ea36a |
| `deploy/diag_login.sh` | 85 | fe2f6ea8344f |
| `deploy/fix_login.sh` | 54 | 338e4d6189ec |
| `deploy/nginx.conf` | 123 | bb5f3988d53e |
| `deploy/qf-thrash-guard.sh` | 24 | 5ff644ca425e |
| `deploy/quantforge-ai-picks.service` | 14 | 84e9923dbb2e |
| `deploy/quantforge-ai-picks.timer` | 12 | 1b9a0075ada3 |
| `deploy/quantforge-price-surge.service` | 14 | d10160dbc2d8 |
| `deploy/quantforge-price-surge.timer` | 12 | c24c5eb281a9 |
| `deploy/quantforge.service` | 36 | 4409617b2e90 |
| `deploy/refresh_ai_picks.sh` | 39 | df32fdd8177a |
| `deploy/refresh_price_surge.sh` | 33 | 419f4a08eb12 |
| `deploy_to_server.py` | 232 | a3d1712175e3 |
| `fenchuan_blog/index.html` | 229 | a7a72048d196 |
| `fenchuan_blog/login.py` | 99 | f38f8cfb9b97 |
| `fenchuan_blog/server.py` | 377 | e6d7b19adbae |
| `plugins/logger_plugin.py` | 74 | 1c7dc29441b2 |
| `pyproject.toml` | 71 | cc4fc5b82a56 |
| `run_backend.bat` | 34 | a7aeea993082 |
| `scripts/check_server.py` | 69 | 093183fa8635 |
| `scripts/generate_excel.py` | 266 | 5237ad53635e |
| `scripts/generate_titles.py` | 184 | 5b35e9f0801b |
| `scripts/qq_backfill_safe.py` | 60 | 3cd17532106b |
| `scripts/qq_watchdog.py` | 450 | 1b4f6ba0d4ad |
| `scripts/quant_profile_replay.py` | 279 | 9e8ea1c50291 |
| `scripts/quant_profile_variant.py` | 181 | 6ce385ed1153 |
| `scripts/refresh_ai_picks.ps1` | 38 | 6505fc694c28 |
| `scripts/refresh_price_surge.ps1` | 33 | c9cf1272e482 |
| `scripts/research_institution_winrate.py` | 79 | df1c28c0d22e |
| `scripts/run_keyword_once.py` | 48 | 11b323ee095a |
| `scripts/run_mlcc.py` | 14 | c13d2cfe2cfb |
| `scripts/run_wuli_ai.py` | 42 | 152005570fc1 |
| `scripts/sync_reports.py` | 42 | cac6d48f6291 |
| `scripts/wechat_mp_probe.py` | 170 | cd4de85d4cb7 |
| `skills/quantforge-query/scripts/qf.py` | 239 | faec8140c467 |
| `src/quantforge/__init__.py` | 3 | e4751d7c8e3d |
| `src/quantforge/analysis/__init__.py` | 19 | 0e7995d65e98 |
| `src/quantforge/analysis/add_signal.py` | 137 | 9ad595935e41 |
| `src/quantforge/analysis/ai_materials.py` | 724 | f591dffb5b61 |
| `src/quantforge/analysis/darkflow.py` | 385 | 3b70d9ce2448 |
| `src/quantforge/analysis/etf_flow.py` | 1089 | ef2e268b6979 |
| `src/quantforge/analysis/jegap.py` | 573 | a9868d0c76b9 |
| `src/quantforge/analysis/mainforce.py` | 910 | 5697a6510de4 |
| `src/quantforge/analysis/momentum.py` | 693 | 2d694fd8e17a |
| `src/quantforge/analysis/national_team.py` | 421 | bf7c024beb96 |
| `src/quantforge/analysis/trend_dimensions.py` | 670 | ca1bab6f827b |
| `src/quantforge/analysis/trend_engine.py` | 471 | 7c5c51f29590 |
| `src/quantforge/analysis/trend_settle.py` | 129 | d473af51ec3f |
| `src/quantforge/api/__init__.py` | 0 | e3b0c44298fc |
| `src/quantforge/api/ai_client.py` | 904 | 3b06dad39e78 |
| `src/quantforge/api/app.py` | 681 | 26daa97782ff |
| `src/quantforge/api/deps.py` | 29 | e03d890f8850 |
| `src/quantforge/api/disk_watch.py` | 87 | d04cb8120822 |
| `src/quantforge/api/endpoint_warmer.py` | 96 | 6c1c2ad720cc |
| `src/quantforge/api/research_helpers.py` | 852 | 6ae5da9c76b0 |
| `src/quantforge/api/research_lib.py` | 489 | 7b5aaecaa44e |
| `src/quantforge/api/research_winrate.py` | 297 | 049430cf5718 |
| `src/quantforge/api/routes/__init__.py` | 0 | e3b0c44298fc |
| `src/quantforge/api/routes/add_signal.py` | 354 | c83d22d3313b |
| `src/quantforge/api/routes/admin.py` | 610 | 610e6b697465 |
| `src/quantforge/api/routes/ai_materials.py` | 74 | e592c8990cef |
| `src/quantforge/api/routes/ai_picks.py` | 4204 | cfa7d1a2cc27 |
| `src/quantforge/api/routes/ai_replay.py` | 132 | 88821a944b94 |
| `src/quantforge/api/routes/alert.py` | 659 | 1f04eac3fa48 |
| `src/quantforge/api/routes/android.py` | 183 | fbd931f2c1c1 |
| `src/quantforge/api/routes/auth.py` | 547 | ed98ebeb35c9 |
| `src/quantforge/api/routes/backtest.py` | 232 | d00e8ad21c84 |
| `src/quantforge/api/routes/blog.py` | 1192 | b55ab3f87ffd |
| `src/quantforge/api/routes/capital_flow.py` | 423 | 6d17e34dc465 |
| `src/quantforge/api/routes/chat.py` | 1297 | 81361130b852 |
| `src/quantforge/api/routes/daily_summary.py` | 566 | 80ea7c1717e9 |
| `src/quantforge/api/routes/factor_research.py` | 141 | 5b125616d36a |
| `src/quantforge/api/routes/feishu.py` | 1932 | 9970184e3861 |
| `src/quantforge/api/routes/fenchuan.py` | 856 | 6da53d09eed2 |
| `src/quantforge/api/routes/home.py` | 1292 | 3ca7ee0d005b |
| `src/quantforge/api/routes/lianban.py` | 1148 | c713eb7fce00 |
| `src/quantforge/api/routes/llm_stats.py` | 151 | fe3e76e09436 |
| `src/quantforge/api/routes/market.py` | 1969 | ac712809ae9d |
| `src/quantforge/api/routes/market_overview.py` | 706 | 1d7509816687 |
| `src/quantforge/api/routes/morning.py` | 1459 | b63687c0dbb7 |
| `src/quantforge/api/routes/national_team.py` | 224 | 679b010bc417 |
| `src/quantforge/api/routes/news.py` | 1353 | 9d1580a16a74 |
| `src/quantforge/api/routes/notification.py` | 77 | 516cfbe61443 |
| `src/quantforge/api/routes/overheat.py` | 446 | ecadbede18a5 |
| `src/quantforge/api/routes/oversold.py` | 541 | 142de3613560 |
| `src/quantforge/api/routes/predictions.py` | 209 | b2c60c94227f |
| `src/quantforge/api/routes/price_surge.py` | 1181 | a29586102f98 |
| `src/quantforge/api/routes/push.py` | 1525 | f12645286a40 |
| `src/quantforge/api/routes/qq_group.py` | 950 | dd9ee052d759 |
| `src/quantforge/api/routes/quant_pipeline.py` | 309 | 7c4b8e6a874f |
| `src/quantforge/api/routes/quarterly.py` | 1811 | 0ec3ea38b255 |
| `src/quantforge/api/routes/research.py` | 3846 | 205f8b43c9a0 |
| `src/quantforge/api/routes/review.py` | 490 | cdcb79a01cc5 |
| `src/quantforge/api/routes/review_framework.py` | 1317 | e18390c296ec |
| `src/quantforge/api/routes/screener.py` | 226 | 77a1238dbfc4 |
| `src/quantforge/api/routes/sector.py` | 1571 | 07ab2c3eeb8d |
| `src/quantforge/api/routes/sector_leaders.py` | 504 | 14deb29e01bb |
| `src/quantforge/api/routes/sentiment_monitor.py` | 946 | 4e50e9d5f356 |
| `src/quantforge/api/routes/signal_hub.py` | 209 | 5efae7280ed1 |
| `src/quantforge/api/routes/signal_push.py` | 453 | a01d2a65ab3d |
| `src/quantforge/api/routes/stock_analysis.py` | 1556 | 93617796fb65 |
| `src/quantforge/api/routes/stock_compare.py` | 215 | 9ddab6f5c0cc |
| `src/quantforge/api/routes/stock_data.py` | 410 | 01bf8f5bf453 |
| `src/quantforge/api/routes/strategy.py` | 298 | dd2c8563af2b |
| `src/quantforge/api/routes/strategy_editor.py` | 304 | ec46c190550d |
| `src/quantforge/api/routes/system.py` | 22 | d51b8f80040d |
| `src/quantforge/api/routes/trend.py` | 764 | 8a3a36194d2a |
| `src/quantforge/api/routes/us_map.py` | 468 | 6c78dffcc4f8 |
| `src/quantforge/api/routes/watchlist.py` | 712 | 7377edae6ad7 |
| `src/quantforge/api/routes/yaml_strategy.py` | 237 | 46f6d7e4d692 |
| `src/quantforge/backtest/__init__.py` | 0 | e3b0c44298fc |
| `src/quantforge/backtest/ai_replay.py` | 452 | 9c9fc46af9cf |
| `src/quantforge/backtest/analyzer.py` | 167 | f240bcd3be5d |
| `src/quantforge/backtest/engine.py` | 291 | 192f573b0aa3 |
| `src/quantforge/backtest/optimizer.py` | 380 | d3e4c35c414c |
| `src/quantforge/backtest/report.py` | 326 | a40ba685f77b |
| `src/quantforge/cli.py` | 190 | be38f30905bf |
| `src/quantforge/core/__init__.py` | 0 | e3b0c44298fc |
| `src/quantforge/core/constants.py` | 81 | 3f030206b067 |
| `src/quantforge/core/datatypes.py` | 122 | 10510c3291c2 |
| `src/quantforge/core/engine.py` | 191 | df50d2912139 |
| `src/quantforge/core/errors.py` | 41 | 500ff3baeed5 |
| `src/quantforge/core/event.py` | 97 | 74f3afd0222b |
| `src/quantforge/core/settings.py` | 72 | 80b4ca8c4f3c |
| `src/quantforge/data/__init__.py` | 0 | e3b0c44298fc |
| `src/quantforge/data/feed/__init__.py` | 0 | e3b0c44298fc |
| `src/quantforge/data/feed/akshare_compat.py` | 51 | 133e864c135c |
| `src/quantforge/data/feed/akshare_feed.py` | 162 | a97c7d08576d |
| `src/quantforge/data/feed/base.py` | 35 | 6cd181b6a9d7 |
| `src/quantforge/data/feed/datasource.py` | 43 | 07ab0f79c273 |
| `src/quantforge/data/feed/efinance_feed.py` | 183 | aeddce997106 |
| `src/quantforge/data/feed/em_mirror.py` | 15 | d13a1627b05b |
| `src/quantforge/data/feed/executor.py` | 47 | 060b0ae416e0 |
| `src/quantforge/data/feed/feishu.py` | 551 | 2dc3f36cc78a |
| `src/quantforge/data/feed/feishu_ocr.py` | 297 | be4d02893778 |
| `src/quantforge/data/feed/global_stock.py` | 140 | ecf4496a4327 |
| `src/quantforge/data/feed/ifind_feed.py` | 264 | 20f75dbfac9d |
| `src/quantforge/data/feed/jiuyan.py` | 198 | 15f77effc6eb |
| `src/quantforge/data/feed/mootdx_feed.py` | 546 | 8ba965575a07 |
| `src/quantforge/data/feed/snapshot.py` | 247 | dfec79408783 |
| `src/quantforge/data/feed/sw_industry.py` | 123 | fd0d0941cadd |
| `src/quantforge/data/feed/ths_concept.py` | 522 | 841c9bedcecc |
| `src/quantforge/data/feed/us_sectors.py` | 1076 | 44285c5464c5 |
| `src/quantforge/data/feed/web_search.py` | 134 | 3b7f04da2675 |
| `src/quantforge/data/feed/youdao.py` | 253 | af710ea060a2 |
| `src/quantforge/data/feed/zsxq.py` | 381 | 727770bdb594 |
| `src/quantforge/data/manager.py` | 175 | 3a539bb33e76 |
| `src/quantforge/data/realtime.py` | 206 | a03eaa1d99f5 |
| `src/quantforge/data/storage/__init__.py` | 10 | 1ed9045fb6e1 |
| `src/quantforge/data/storage/db_cache.py` | 5458 | f39190697694 |
| `src/quantforge/data/storage/parquet_store.py` | 81 | 65fd7877a002 |
| `src/quantforge/data/storage/stock_meta_cache.py` | 244 | 6f1faac9b106 |
| `src/quantforge/execution/__init__.py` | 0 | e3b0c44298fc |
| `src/quantforge/execution/algo/__init__.py` | 0 | e3b0c44298fc |
| `src/quantforge/execution/gateway/__init__.py` | 0 | e3b0c44298fc |
| `src/quantforge/execution/gateway/base.py` | 21 | 435fb027b7f0 |
| `src/quantforge/execution/gateway/paper.py` | 369 | 6d4c024aad7b |
| `src/quantforge/execution/gateway/sim.py` | 257 | 055e4cb4f13d |
| `src/quantforge/execution/signal_bus.py` | 139 | b63f7a2fb652 |
| `src/quantforge/factor/__init__.py` | 0 | e3b0c44298fc |
| `src/quantforge/factor/analysis.py` | 172 | ad13e310dd11 |
| `src/quantforge/factor/base.py` | 41 | 0942639cadaa |
| `src/quantforge/factor/engine.py` | 102 | eac86e9c4419 |
| `src/quantforge/factor/library/__init__.py` | 0 | e3b0c44298fc |
| `src/quantforge/factor/library/technical.py` | 429 | 5064a01e85e9 |
| `src/quantforge/model/__init__.py` | 0 | e3b0c44298fc |
| `src/quantforge/model/base.py` | 47 | ef0a18074312 |
| `src/quantforge/model/engine.py` | 152 | 2ac3788d5d06 |
| `src/quantforge/model/evaluation.py` | 121 | a6f9776e1c2a |
| `src/quantforge/model/feature.py` | 148 | 984dc6f74f2f |
| `src/quantforge/model/zoo/__init__.py` | 0 | e3b0c44298fc |
| `src/quantforge/model/zoo/lightgbm_model.py` | 101 | 602137f7d302 |
| `src/quantforge/notification/__init__.py` | 3 | 113d36e9f52f |
| `src/quantforge/notification/base.py` | 28 | 88eb18b40883 |
| `src/quantforge/notification/email_sender.py` | 71 | 5604444c7921 |
| `src/quantforge/notification/feishu.py` | 60 | 268e4501fe11 |
| `src/quantforge/notification/manager.py` | 179 | 0238ea70e44a |
| `src/quantforge/notification/telegram.py` | 47 | 73c51276f4f9 |
| `src/quantforge/notification/wecom.py` | 46 | 2b6a5290f5c6 |
| `src/quantforge/plugin/__init__.py` | 0 | e3b0c44298fc |
| `src/quantforge/plugin/base.py` | 77 | ed40a7c6559c |
| `src/quantforge/plugin/hooks.py` | 46 | 87dbd43c3d01 |
| `src/quantforge/plugin/manager.py` | 122 | 0e2cee575b57 |
| `src/quantforge/portfolio/__init__.py` | 0 | e3b0c44298fc |
| `src/quantforge/portfolio/allocator.py` | 102 | 221232ba0354 |
| `src/quantforge/portfolio/manager.py` | 314 | fbbd7209a794 |
| `src/quantforge/prediction/__init__.py` | 3 | 36d6907632c6 |
| `src/quantforge/prediction/tracker.py` | 1028 | fb7206f6d8b9 |
| `src/quantforge/quant/__init__.py` | 12 | 6161fdc207d4 |
| `src/quantforge/quant/backtest.py` | 320 | ddc9b68550d4 |
| `src/quantforge/quant/fusion.py` | 181 | c513e61bc8c0 |
| `src/quantforge/quant/live.py` | 244 | 0150088b70b4 |
| `src/quantforge/quant/paper.py` | 466 | 6670ec44b9de |
| `src/quantforge/quant/pipeline.py` | 317 | 73fda69b43d2 |
| `src/quantforge/quant/replay.py` | 320 | ab5e09de4cc2 |
| `src/quantforge/quant/report.py` | 140 | da99a68dbec1 |
| `src/quantforge/quant/signals.py` | 514 | a218ade44746 |
| `src/quantforge/quant/strategy.py` | 108 | c298d72dd151 |
| `src/quantforge/research/__init__.py` | 9 | 739bed489655 |
| `src/quantforge/research/layered.py` | 222 | b8ee41a59237 |
| `src/quantforge/research/panel.py` | 221 | be2faaaa8d73 |
| `src/quantforge/research/pipeline.py` | 285 | 6cfc3e7e53b8 |
| `src/quantforge/research/report.py` | 238 | 96fd1a59fda9 |
| `src/quantforge/risk/__init__.py` | 0 | e3b0c44298fc |
| `src/quantforge/risk/manager.py` | 138 | e8d47fdde483 |
| `src/quantforge/risk/rules/__init__.py` | 15 | 64a0638b665f |
| `src/quantforge/risk/rules/anti_chase.py` | 101 | ee1613d1dd9f |
| `src/quantforge/risk/rules/base.py` | 40 | 4a662b47f590 |
| `src/quantforge/risk/rules/concentration.py` | 65 | 4ff3ba9235c8 |
| `src/quantforge/risk/rules/drawdown_limit.py` | 70 | c1710ab25026 |
| `src/quantforge/risk/rules/position_limit.py` | 81 | 30862da8107e |
| `src/quantforge/risk/rules/stop_loss.py` | 66 | c03f0bba475e |
| `src/quantforge/risk/rules/trend_alignment.py` | 94 | 7a98b39fcc84 |
| `src/quantforge/screener/__init__.py` | 1 | 03feb3426fee |
| `src/quantforge/screener/cache.py` | 119 | 1bd50d3c5284 |
| `src/quantforge/screener/engine.py` | 237 | 5d793b3dfb22 |
| `src/quantforge/screener/factors/__init__.py` | 1 | 7d347fadee43 |
| `src/quantforge/screener/factors/fundamental.py` | 275 | dc8e41a97e34 |
| `src/quantforge/screener/scorer.py` | 80 | da4593ba4c89 |
| `src/quantforge/screener/strategies.py` | 19 | c3a4923b179e |
| `src/quantforge/screener/universe.py` | 187 | 633ef7ac1a12 |
| `src/quantforge/strategy/__init__.py` | 0 | e3b0c44298fc |
| `src/quantforge/strategy/base.py` | 51 | b77fef892132 |
| `src/quantforge/strategy/context.py` | 194 | 07cf9d161e41 |
| `src/quantforge/strategy/template/__init__.py` | 0 | e3b0c44298fc |
| `src/quantforge/strategy/template/factor_based.py` | 152 | 51d1bdcc0b2e |
| `src/quantforge/strategy/yaml_registry.py` | 208 | fc1e44dfd214 |
| `src/quantforge/strategy/yaml_strategy.py` | 217 | db945c059fc9 |
| `start_backend.bat` | 19 | 6a038dd37e7c |
| `start_frontend.bat` | 19 | 55ea8cd4ed2b |
| `strategies/examples/adaptive_momentum.py` | 150 | c1e9be61269f |
| `strategies/examples/ai_pick_strategies.py` | 138 | a66ee7be5592 |
| `strategies/examples/bollinger_breakout.py` | 123 | 91a15c95b99e |
| `strategies/examples/chandelier_exit.py` | 121 | b0b4b7358406 |
| `strategies/examples/dual_ma_strategy.py` | 105 | 8b744c124f4e |
| `strategies/examples/ensemble_voting.py` | 158 | 3898d3bfb1f3 |
| `strategies/examples/grid_trading.py` | 129 | 8e80a9bc14b2 |
| `strategies/examples/keltner_channel.py` | 129 | b2708f3c2508 |
| `strategies/examples/macd_strategy.py` | 117 | 7b311ea99f4f |
| `strategies/examples/ml_alpha_strategy.py` | 45 | 6a782db97b69 |
| `strategies/examples/rsi_mean_revert.py` | 125 | 3e4c4e4da088 |
| `strategies/examples/turtle_breakout.py` | 118 | e6afb4b1e08e |
| `strategies/examples/volume_price_breakout.py` | 116 | 920e4774152e |
| `strategies/yaml/adx_trend.yaml` | 53 | d020e0daa8f6 |
| `strategies/yaml/after_hours_big_deal.yaml` | 54 | 6d27747af0a7 |
| `strategies/yaml/ai_semiconductor.yaml` | 53 | c264be3a1400 |
| `strategies/yaml/analyst_upgrade.yaml` | 62 | 56de2b3abc6f |
| `strategies/yaml/asset_injection.yaml` | 51 | 99ed2400a0b6 |
| `strategies/yaml/bear_market_defense.yaml` | 61 | 71ac6830b0f6 |
| `strategies/yaml/big_order_tracking.yaml` | 64 | f337bb95f159 |
| `strategies/yaml/boll_squeeze.yaml` | 62 | 98670a87ad31 |
| `strategies/yaml/calendar_effect.yaml` | 62 | a3e561cf4323 |
| `strategies/yaml/cash_cow.yaml` | 62 | d4089fd25a23 |
| `strategies/yaml/cash_flow_positive.yaml` | 55 | 3d8d69f53783 |
| `strategies/yaml/cci_breakout.yaml` | 54 | fc3c9d32a01c |
| `strategies/yaml/chip_concentration.yaml` | 59 | 8517321d388b |
| `strategies/yaml/consumer_upgrade.yaml` | 55 | b5ba5836d1f9 |
| `strategies/yaml/convertible_arbitrage.yaml` | 54 | eefcc31da340 |
| `strategies/yaml/cross_market_arb.yaml` | 63 | 05b385cff547 |
| `strategies/yaml/deep_value_rebound.yaml` | 63 | 28095d2ee8d1 |
| `strategies/yaml/dividend_growth.yaml` | 57 | c8019999da68 |
| `strategies/yaml/dividend_yield.yaml` | 62 | abe72a5b9262 |
| `strategies/yaml/doji_reversal.yaml` | 51 | ba8b20cc04a6 |
| `strategies/yaml/double_bottom.yaml` | 55 | 2a3c55008012 |
| `strategies/yaml/dragon_lead.yaml` | 63 | 7778b69e223a |
| `strategies/yaml/dual_low.yaml` | 62 | 334f85006f5d |
| `strategies/yaml/earnings_pre_disclosure.yaml` | 53 | 8e24a4840828 |
| `strategies/yaml/earnings_surprise.yaml` | 60 | 65038e49cbe5 |
| `strategies/yaml/engulfing_bottom.yaml` | 63 | af66ede94388 |
| `strategies/yaml/etf_arbitrage.yaml` | 59 | a056e54d7edc |
| `strategies/yaml/fallen_angel.yaml` | 63 | 84c27aeb02e5 |
| `strategies/yaml/fibonacci_retracement.yaml` | 55 | c66d1d05ce8a |
| `strategies/yaml/flag_pattern.yaml` | 65 | f8ea38c67515 |
| `strategies/yaml/free_cash_flow.yaml` | 55 | 98c500400a5f |
| `strategies/yaml/gap_fill.yaml` | 62 | 58dbadb9a39c |
| `strategies/yaml/garp.yaml` | 61 | 022b8a117b99 |
| `strategies/yaml/global_macro_china.yaml` | 52 | 088c5891a375 |
| `strategies/yaml/green_energy_storage.yaml` | 53 | f82e3b4fb71a |
| `strategies/yaml/hammer_candle.yaml` | 52 | 157ae64c64c4 |
| `strategies/yaml/head_shoulder_bottom.yaml` | 61 | c5920f18df6e |
| `strategies/yaml/hidden_champion.yaml` | 59 | 11a522bd0e85 |
| `strategies/yaml/high_roe_value.yaml` | 64 | 71a1d7dc2b15 |
| `strategies/yaml/high_turnover_momentum.yaml` | 53 | 8bece34ea1ae |
| `strategies/yaml/index_constituent_add.yaml` | 52 | 10be46e65af3 |
| `strategies/yaml/index_enhance.yaml` | 62 | a71fc248b71b |
| `strategies/yaml/index_rebalance.yaml` | 63 | 2052bd60c1da |
| `strategies/yaml/industry_cycle_bottom.yaml` | 52 | 7bb5aed3711d |
| `strategies/yaml/insider_net_buy.yaml` | 62 | 25b75491a77e |
| `strategies/yaml/institutional_tracker.yaml` | 63 | 95b756c600df |
| `strategies/yaml/intraday_momentum.yaml` | 53 | 9fa995bdcf7b |
| `strategies/yaml/ipo_lock_expiry.yaml` | 61 | 09a289797bc6 |
| `strategies/yaml/ipo_new_stock.yaml` | 64 | 6ed9bdcade82 |
| `strategies/yaml/kd_oversold.yaml` | 60 | da2fe8045948 |
| `strategies/yaml/keltner_breakout.yaml` | 55 | b51794afcc15 |
| `strategies/yaml/low_analyst_pe.yaml` | 62 | 4ebb81f31e29 |
| `strategies/yaml/low_correlation_alpha.yaml` | 55 | f320d5559ff6 |
| `strategies/yaml/low_ev_ebitda.yaml` | 54 | 10994bd7652f |
| `strategies/yaml/low_pb_growth.yaml` | 64 | 8f33591502a8 |
| `strategies/yaml/low_price_stock.yaml` | 54 | 605a524ffd7b |
| `strategies/yaml/low_turnover_value.yaml` | 64 | 9c518b9fe2c9 |
| `strategies/yaml/ma_golden_cross.yaml` | 60 | 22f0116eeabb |
| `strategies/yaml/macd_divergence.yaml` | 61 | adfc9d09c951 |
| `strategies/yaml/machine_learning_alpha.yaml` | 54 | b2b4d5ec04bf |
| `strategies/yaml/macro_cycle.yaml` | 61 | 7c67b870c643 |
| `strategies/yaml/major_contract.yaml` | 53 | 5bcbf6276e6c |
| `strategies/yaml/management_shareholding.yaml` | 53 | cbcc5a463694 |
| `strategies/yaml/margin_expansion.yaml` | 61 | 508ba701f63e |
| `strategies/yaml/mean_reversion_quant.yaml` | 55 | b31e55bc96c9 |
| `strategies/yaml/moat_discount.yaml` | 55 | afc5b32f2520 |
| `strategies/yaml/morning_star.yaml` | 62 | 0abc42e21c7c |
| `strategies/yaml/multi_timeframe.yaml` | 65 | 4b0e148edf72 |
| `strategies/yaml/neglected_stock.yaml` | 63 | 52718828a28c |
| `strategies/yaml/net_net.yaml` | 63 | 0c6560508374 |
| `strategies/yaml/new_energy_theme.yaml` | 53 | dcaa1a8744b0 |
| `strategies/yaml/new_high_breakout.yaml` | 62 | 660c314298fd |
| `strategies/yaml/northbound_follow.yaml` | 61 | 34d7b5126eaf |
| `strategies/yaml/northbound_heavy.yaml` | 53 | dcc7a0817faa |
| `strategies/yaml/oversold_reversal.yaml` | 65 | d24a87d47bf6 |
| `strategies/yaml/pairs_trading.yaml` | 54 | cc0bd97f8a4c |
| `strategies/yaml/parabolic_sar.yaml` | 53 | b7de7831fa4b |
| `strategies/yaml/pb_roe_matrix.yaml` | 62 | ae77ab41cec4 |
| `strategies/yaml/policy_theme.yaml` | 59 | 40f863e0c26e |
| `strategies/yaml/price_channel.yaml` | 55 | 3d6f27b8ea33 |
| `strategies/yaml/product_launch.yaml` | 51 | bf2db2440fa2 |
| `strategies/yaml/quality_momentum.yaml` | 64 | 1254ea86762e |
| `strategies/yaml/quantitative_reversal.yaml` | 64 | 511a5511ad83 |
| `strategies/yaml/repurchase_dragon.yaml` | 61 | 83fa31afad3f |
| `strategies/yaml/revenue_acceleration.yaml` | 54 | 10e9cc2e098d |
| `strategies/yaml/risk_parity.yaml` | 55 | 8c9308d222a4 |
| `strategies/yaml/roe_improvement.yaml` | 54 | 547d04f1f6e3 |
| `strategies/yaml/rsi_momentum.yaml` | 56 | ceff55675bf3 |
| `strategies/yaml/rsi_pullback.yaml` | 62 | db03a6654edd |
| `strategies/yaml/sector_leading.yaml` | 53 | 504ea8d3a8f2 |
| `strategies/yaml/sector_rotation.yaml` | 61 | 8660c56f11b3 |
| `strategies/yaml/share_buyback.yaml` | 53 | e2da8505e029 |
| `strategies/yaml/shrink_pullback.yaml` | 62 | 361982483a0c |
| `strategies/yaml/small_cap_growth.yaml` | 60 | 856ca4ea7140 |
| `strategies/yaml/small_mid_cap_growth.yaml` | 57 | 982dd0968f98 |
| `strategies/yaml/spin_off_reform.yaml` | 59 | 00c9ec823e63 |
| `strategies/yaml/spinoff_listing.yaml` | 61 | 64f2b226ec6f |
| `strategies/yaml/state_owned_reform.yaml` | 63 | 7cc6469003a5 |
| `strategies/yaml/supply_chain_core.yaml` | 51 | 2600865c5e4f |
| `strategies/yaml/t_plus_swing.yaml` | 60 | bf3c5e3ca4b2 |
| `strategies/yaml/technical_reversal_composite.yaml` | 55 | bdd8a7d759c3 |
| `strategies/yaml/three_line_defense.yaml` | 63 | 7731e10a86e6 |
| `strategies/yaml/three_white_soldiers.yaml` | 53 | 0b553f686c57 |
| `strategies/yaml/trend_momentum.yaml` | 66 | 7865dd82685a |
| `strategies/yaml/triple_ma.yaml` | 53 | 722909de6952 |
| `strategies/yaml/turnaround.yaml` | 60 | 98700d62c670 |
| `strategies/yaml/volatility_breakout.yaml` | 55 | a15da84c4253 |
| `strategies/yaml/volatility_contraction.yaml` | 62 | 014c65163cec |
| `strategies/yaml/volume_breakout.yaml` | 61 | cdaf990c8526 |
| `strategies/yaml/volume_price_diverge.yaml` | 63 | 9f571966b381 |
| `strategies/yaml/w_bottom.yaml` | 62 | 85b93714930a |
| `test_more_reports.py` | 26 | 0470023499ab |
| `test_quotes.py` | 7 | 4287b118dd24 |
| `test_reports.py` | 11 | af42fc75aef9 |
| `tests/__init__.py` | 0 | e3b0c44298fc |
| `tests/conftest.py` | 11 | 9930a2262f7f |
| `tests/integration/__init__.py` | 0 | e3b0c44298fc |
| `tests/unit/__init__.py` | 0 | e3b0c44298fc |
| `tests/unit/test_add_signal.py` | 189 | c4fced866e6e |
| `tests/unit/test_ai_materials.py` | 278 | df91b541b808 |
| `tests/unit/test_ai_picks_dip.py` | 165 | f16ba2c28c3d |
| `tests/unit/test_ashare_factors.py` | 106 | e27f843f5689 |
| `tests/unit/test_auth.py` | 167 | e50e2092c45c |
| `tests/unit/test_core.py` | 104 | bc545ed120c6 |
| `tests/unit/test_daily_summary.py` | 323 | d7efb78c8062 |
| `tests/unit/test_datasource.py` | 130 | 38ca4519e33d |
| `tests/unit/test_etf_flow.py` | 280 | 9ecf48f66ef8 |
| `tests/unit/test_factor.py` | 142 | 0b632494bfa4 |
| `tests/unit/test_feishu_ocr_clean.py` | 113 | 04791bc99321 |
| `tests/unit/test_feishu_ocr_pin.py` | 238 | 3c8354f16891 |
| `tests/unit/test_feishu_reauth.py` | 202 | 670fc457d19f |
| `tests/unit/test_feishu_reconcile.py` | 60 | db5a89fcda03 |
| `tests/unit/test_feishu_refine.py` | 217 | b56ed1b0f4e5 |
| `tests/unit/test_global_stock.py` | 81 | bc341bbceb32 |
| `tests/unit/test_hotmoney_dict.py` | 30 | 3453ebeca18d |
| `tests/unit/test_layered_backtest.py` | 112 | 0639afe06e76 |
| `tests/unit/test_lianban.py` | 316 | 3da6a52982a1 |
| `tests/unit/test_macro_timeline.py` | 70 | 8b254d91f2f1 |
| `tests/unit/test_mainforce.py` | 340 | ffc8af48a352 |
| `tests/unit/test_momentum.py` | 127 | 933cf89a8d51 |
| `tests/unit/test_national_team.py` | 173 | 60e11047fb12 |
| `tests/unit/test_push.py` | 1135 | 8134e51354ea |
| `tests/unit/test_qq_group.py` | 368 | 865ea429b3d2 |
| `tests/unit/test_quant_backtest.py` | 195 | a00cc006a19e |
| `tests/unit/test_quant_paper.py` | 342 | e9778e53e9e2 |
| `tests/unit/test_quant_pipeline.py` | 196 | d6626feaf241 |
| `tests/unit/test_research_selfheal.py` | 119 | b20cfb3eb29c |
| `tests/unit/test_review_abnormal.py` | 89 | be3e7388ee95 |
| `tests/unit/test_risk.py` | 172 | 9279153ef5b6 |
| `tests/unit/test_sentiment_monitor.py` | 151 | 5c2f2f3affe3 |
| `tests/unit/test_signal_push.py` | 162 | 7112708559c0 |
| `tests/unit/test_tracker_settle.py` | 259 | 0265ba28666c |
| `tests/unit/test_us_map.py` | 289 | 1757641bdc91 |
| `web/android/app/build.gradle` | 69 | 56b0ac5277a5 |
| `web/android/app/capacitor.build.gradle` | 19 | 7051cadfdbc5 |
| `web/android/app/src/androidTest/java/com/getcapacitor/myapp/ExampleInstrumentedTest.java` | 26 | ff50b4c110a7 |
| `web/android/app/src/main/java/com/quantforge/app/MainActivity.java` | 5 | c0d8e78820ed |
| `web/android/app/src/test/java/com/getcapacitor/myapp/ExampleUnitTest.java` | 18 | d4045ae8fac1 |
| `web/android/build.gradle` | 29 | 46ade7db7afe |
| `web/android/capacitor-cordova-android-plugins/build.gradle` | 59 | 28e3fa281f4d |
| `web/android/capacitor-cordova-android-plugins/cordova.variables.gradle` | 7 | b13104b34f77 |
| `web/android/capacitor.settings.gradle` | 3 | b488e162f552 |
| `web/android/gradlew.bat` | 94 | 1d297e00bd21 |
| `web/android/settings.gradle` | 5 | 6ce098d15ebd |
| `web/android/variables.gradle` | 16 | 83d502c9ed8f |
| `web/index.html` | 21 | 38126ddcbea7 |
| `web/src/App.vue` | 1007 | a4206314e36f |
| `web/src/assets/global.css` | 593 | 2190ee6365c4 |
| `web/src/charts.js` | 34 | 0ff1eecf23cd |
| `web/src/components/BomNode.vue` | 177 | 4dba2e363981 |
| `web/src/components/CapitalFlow4Panel.vue` | 210 | 988a6c5aec8f |
| `web/src/components/ChatStockChart.vue` | 119 | acb14e5fe742 |
| `web/src/components/DialogHost.vue` | 77 | bdec69fd5252 |
| `web/src/components/IndexChartModal.vue` | 358 | 3ae7903bd4a5 |
| `web/src/components/InstitutionWinrate.vue` | 239 | 9b1d83dab54b |
| `web/src/components/OverheatPanel.vue` | 431 | 4d82b0afdea9 |
| `web/src/components/OverheatStockTable.vue` | 159 | 14234266522d |
| `web/src/components/OversoldPanel.vue` | 432 | 9cfa0594921a |
| `web/src/components/OversoldStockTable.vue` | 160 | 1be4f413cbb2 |
| `web/src/components/SectorBoardPanel.vue` | 554 | 2d93b8b05632 |
| `web/src/components/SectorCrowdingPanel.vue` | 1006 | fa3ce3339e19 |
| `web/src/components/SectorLeadersPanel.vue` | 288 | f2ef05aefd4e |
| `web/src/components/StockAnalysisDetail.vue` | 1821 | 92eb319978c7 |
| `web/src/components/StockAnalysisPanel.vue` | 886 | 98576aaeab9d |
| `web/src/components/StockMiniChart.vue` | 230 | 21c6984897b1 |
| `web/src/components/StrategyBacktestPanel.vue` | 392 | 1df4bc1b4d9a |
| `web/src/composables/useAiPicks.js` | 107 | c2262f781d48 |
| `web/src/composables/useDialog.js` | 42 | 4eec7504b10c |
| `web/src/composables/useFenchuan.js` | 100 | 8938b9a48318 |
| `web/src/composables/usePersistentRef.js` | 39 | 5149c8945f2a |
| `web/src/composables/usePush.js` | 65 | c1f52c2c9bd2 |
| `web/src/composables/useResearch.js` | 358 | 8cbdd09b9bd1 |
| `web/src/composables/useXingqiu.js` | 124 | ed0b727d2731 |
| `web/src/main.js` | 215 | b7206f81be6f |
| `web/src/stores/auth.js` | 73 | a5e7567af760 |
| `web/src/stores/research.js` | 74 | 8c0c7871db14 |
| `web/src/stores/watchlist.js` | 471 | 6e726e47e76d |
| `web/src/utils/adminFormat.js` | 45 | ab47509a308d |
| `web/src/utils/chartTheme.js` | 64 | 182b407da475 |
| `web/src/utils/indicators.js` | 154 | a4e480f375a5 |
| `web/src/utils/reportText.js` | 100 | b48c0c206b96 |
| `web/src/views/AdminView.vue` | 2785 | dd194cf8e71e |
| `web/src/views/AiMaterialsView.vue` | 574 | db9de65b61dd |
| `web/src/views/AiPicksView.vue` | 1488 | de6bda07fe7f |
| `web/src/views/AuthView.vue` | 339 | 0ce21a285b41 |
| `web/src/views/BacktestView.vue` | 733 | c3005e2ad6fe |
| `web/src/views/BlogView.vue` | 732 | 12929a5ca150 |
| `web/src/views/ChatView.vue` | 789 | 3dffc317c530 |
| `web/src/views/ClsTelegraphView.vue` | 451 | 73d9b4364e25 |
| `web/src/views/DailyReportView.vue` | 886 | 7122fbd071e4 |
| `web/src/views/DailySummaryView.vue` | 251 | 0efde418f480 |
| `web/src/views/Dashboard.vue` | 1020 | 1d3ca842e544 |
| `web/src/views/FactorResearchView.vue` | 470 | 9b4fe6dd27ab |
| `web/src/views/FeishuView.vue` | 1516 | 6957f0259dbe |
| `web/src/views/FenchuanView.vue` | 570 | 8b620a784036 |
| `web/src/views/IndustryResearchDashboard.vue` | 2157 | ec9d2d470e59 |
| `web/src/views/LianbanView.vue` | 802 | 04c7cad3a1d0 |
| `web/src/views/LlmStatsView.vue` | 378 | a1d3bac63266 |
| `web/src/views/MarketHubView.vue` | 767 | be369e39b6de |
| `web/src/views/MarketOverviewView.vue` | 422 | 9f1e79171fea |
| `web/src/views/NationalTeamView.vue` | 756 | e0ae507a46dd |
| `web/src/views/OverheatView.vue` | 23 | 5aa0c9e93241 |
| `web/src/views/OversoldView.vue` | 26 | 95457b692d3b |
| `web/src/views/PriceSurgeView.vue` | 957 | c02e3161a9be |
| `web/src/views/QuantPipelineView.vue` | 1025 | 34a38c8715eb |
| `web/src/views/QuarterlyView.vue` | 1179 | fc08eebd4c04 |
| `web/src/views/ReportsView.vue` | 422 | 8640917943d4 |
| `web/src/views/ScreenerView.vue` | 1323 | 5b584147a695 |
| `web/src/views/SectorCrowdingView.vue` | 26 | 3b6b6772caa7 |
| `web/src/views/SectorLeadersView.vue` | 26 | 506685a5c290 |
| `web/src/views/SentimentMonitorView.vue` | 454 | 6b6a0e160013 |
| `web/src/views/StockCompareView.vue` | 494 | 3aeddb024418 |
| `web/src/views/StockPage.vue` | 46 | c50b970bfb15 |
| `web/src/views/TrendPredictionView.vue` | 1065 | 5c6e77ad316a |
| `web/src/views/UsMapView.vue` | 464 | 019b522eae83 |
| `web/src/views/VerifyDetailView.vue` | 758 | 86c0e49735b3 |
| `web/src/views/VerifyView.vue` | 1339 | cdeed7711508 |
| `web/src/views/WatchlistView.vue` | 2811 | 626ec66b3a38 |
| `web/vite.config.js` | 20 | 849dbeab9a89 |
| `启动.bat` | 69 | 15abd8e9a983 |
