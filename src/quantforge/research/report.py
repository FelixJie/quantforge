"""HTML report generator for factor research results.

Self-contained single-file HTML (ECharts via CDN), 复用 backtest/report.py 的
自包含风格。图表: 概览卡片 + 每因子(IC 卡片/每日IC/分层净值/多空/衰减/各档年化)
+ 因子相关热力图。整个 ResearchResult 序列化成 JSON 嵌入, 前端 JS 渲染。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from quantforge.research.pipeline import ResearchResult

_ECHARTS_CDN = "https://unpkg.com/echarts@5.4.3/dist/echarts.min.js"


def generate_research_report(
    result: "ResearchResult",
    output_path: str | Path | None = None,
    title: str | None = None,
) -> str:
    """生成自包含 HTML 因子研究报告。

    Args:
        result: FactorResearchRunner.run() 的结果。
        output_path: 给定则写入文件。
        title: 报告标题。

    Returns:
        HTML 字符串。
    """
    data = result.to_dict()
    payload = json.dumps(data, ensure_ascii=False, default=str)
    cfg = data["config"]
    title = title or (
        f"因子研究报告 | {len(data['factors'])} 因子 | "
        f"{cfg.get('lookback_days', 250)} 日"
    )
    html = (
        _TEMPLATE
        .replace("__TITLE__", _esc(title))
        .replace("__ECHARTS_CDN__", _ECHARTS_CDN)
        .replace("__PAYLOAD__", payload)
    )
    if output_path:
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_text(html, encoding="utf-8")
    return html


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>__TITLE__</title>
<script src="__ECHARTS_CDN__"></script>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",sans-serif;background:#f5f6fa;color:#2c3e50;padding:20px}
h1{font-size:22px;margin-bottom:4px}
.sub{color:#7f8c8d;font-size:13px;margin-bottom:18px}
.overview{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin-bottom:24px}
.card{background:#fff;border-radius:8px;padding:14px 16px;box-shadow:0 1px 3px rgba(0,0,0,.08)}
.card .k{font-size:12px;color:#95a5a6;margin-bottom:4px}
.card .v{font-size:20px;font-weight:600}
.card .v.pos{color:#e74c3c}.card .v.neg{color:#27ae60}
.factor{background:#fff;border-radius:10px;padding:20px;margin-bottom:20px;box-shadow:0 1px 4px rgba(0,0,0,.08)}
.factor h2{font-size:17px;margin-bottom:2px}
.factor .desc{font-size:12px;color:#95a5a6;margin-bottom:14px}
.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:10px;margin-bottom:16px}
.metric{background:#f8f9fb;border-radius:6px;padding:10px 12px}
.metric .k{font-size:11px;color:#95a5a6}
.metric .v{font-size:16px;font-weight:600;margin-top:2px}
.charts{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.chart{height:280px;border:1px solid #eef0f4;border-radius:6px}
.chart.wide{grid-column:1/3;height:320px}
.chart .title{position:relative}
.heatmap-section{background:#fff;border-radius:10px;padding:20px;margin-bottom:20px;box-shadow:0 1px 4px rgba(0,0,0,.08)}
.heatmap-section h2{font-size:17px;margin-bottom:14px}
#heatmap{height:420px}
@media(max-width:900px){.charts{grid-template-columns:1fr}.chart.wide{grid-column:auto}}
</style>
</head>
<body>
<h1>__TITLE__</h1>
<div class="sub" id="sub"></div>
<div class="overview" id="overview"></div>
<div id="factors"></div>
<div class="heatmap-section">
  <h2>因子相关性矩阵</h2>
  <div id="heatmap"></div>
</div>
<script>
const DATA = __PAYLOAD__;
function pct(v){return v==null?'-':(v*100).toFixed(2)+'%';}
function num(v,d){d=d==null?4:d;return v==null?'-':Number(v).toFixed(d);}
function cls(v){return v==null?'':(v>=0?'pos':'neg');}
// 概览
const cfg=DATA.config;
document.getElementById('sub').textContent='生成于 '+DATA.generated_at;
const ov=document.getElementById('overview');
ov.innerHTML=[
  ['因子数',DATA.factor_names.length],
  ['股票数',DATA.n_stocks],
  ['交易日',DATA.n_days],
  ['面板行数',DATA.panel_rows],
  ['回看天数',cfg.lookback_days],
  ['分档数',cfg.n_layers],
  ['起止',(cfg.start_date||'—')+' ~ '+(cfg.end_date||'—')]
].map(([k,v])=>'<div class="card"><div class="k">'+k+'</div><div class="v">'+v+'</div></div>').join('');

// 每因子渲染
const fc=document.getElementById('factors');
DATA.factors.forEach((f,idx)=>{
  const ic=f.ic_summary||{};
  const m=f.layered.metrics||{};
  const ann=m.layer_annual_returns||{};
  const annEntries=Object.keys(ann).sort((a,b)=>+a-+b).map(k=>[+k,ann[k]]);
  const div=document.createElement('div');
  div.className='factor';
  div.innerHTML='<h2>'+f.name+'</h2>'+
    '<div class="desc">'+(f.description||'')+' · '+f.category+' · window='+f.window+'</div>'+
    '<div class="metrics">'+
      mkMetric('IC均值',num(ic.IC_mean,3),cls(ic.IC_mean))+
      mkMetric('ICIR',num(ic.ICIR,3),cls(ic.ICIR))+
      mkMetric('IC胜率',pct(ic.positive_pct))+
      mkMetric('|IC|均值',num(ic.abs_IC_mean,3))+
      mkMetric('单调性',num(m.monotonicity,3),cls(m.monotonicity))+
      mkMetric('多空年化',pct(m.long_short_annual),cls(m.long_short_annual))+
      mkMetric('多空夏普',num(m.long_short_sharpe,3),cls(m.long_short_sharpe))+
      mkMetric('最大回撤',pct(m.max_drawdown),'neg')+
    '</div>'+
    '<div class="charts">'+
      '<div class="chart wide" id="ic-'+idx+'"></div>'+
      '<div class="chart wide" id="nav-'+idx+'"></div>'+
      '<div class="chart" id="ls-'+idx+'"></div>'+
      '<div class="chart" id="decay-'+idx+'"></div>'+
      '<div class="chart" id="ann-'+idx+'"></div>'+
      '<div class="chart" id="corr-'+idx+'"></div>'+
    '</div>';
  fc.appendChild(div);
  // 1. 每日 IC
  const dic=f.daily_ic||[];
  const icDates=dic.map(x=>x.date);
  const icVals=dic.map(x=>x.ic);
  const icMA=ma(icVals,20);
  chart('ic-'+idx,{title:{text:'每日 IC',left:'center',textStyle:{fontSize:13}},
    tooltip:{trigger:'axis'},
    legend:{data:['IC','20日均线'],top:25},
    grid:{top:55,left:50,right:20,bottom:30},
    xAxis:{type:'category',data:icDates},
    yAxis:{type:'value'},
    series:[
      {name:'IC',type:'line',data:icVals,showSymbol:false,lineStyle:{width:1,color:'#3498db'},itemStyle:{color:'#3498db'}},
      {name:'20日均线',type:'line',data:icMA,showSymbol:false,smooth:true,lineStyle:{width:2,color:'#e67e22'}}
    ]});
  // 2. 分层净值
  const nav=f.layered.layer_nav||{};
  const navDates=Object.keys(nav[Object.keys(nav)[0]]||{});
  const navSeries=Object.keys(nav).sort().map(layer=>({name:layer,type:'line',showSymbol:false,data:navDates.map(d=>nav[layer][d])}));
  const colors=['#27ae60','#2ecc71','#95a5a6','#f39c12','#e67e22','#e74c3c','#c0392b','#8e44ad'];
  chart('nav-'+idx,{title:{text:'分层净值 (L1=因子最低档, Ln=最高档)',left:'center',textStyle:{fontSize:13}},
    tooltip:{trigger:'axis'},
    legend:{top:25},
    grid:{top:55,left:55,right:20,bottom:30},
    xAxis:{type:'category',data:navDates},
    yAxis:{type:'value',scale:true},
    color:colors,
    series:navSeries});
  // 3. 多空净值
  const ls=f.layered.long_short_nav||{};
  const lsDates=Object.keys(ls);
  chart('ls-'+idx,{title:{text:'多空净值',left:'center',textStyle:{fontSize:13}},
    tooltip:{trigger:'axis'},
    grid:{top:50,left:55,right:20,bottom:30},
    xAxis:{type:'category',data:lsDates},
    yAxis:{type:'value',scale:true},
    series:[{type:'line',showSymbol:false,data:lsDates.map(d=>ls[d]),areaStyle:{opacity:.1},lineStyle:{color:'#9b59b6'}}]});
  // 4. 衰减
  const dec=f.decay||[];
  chart('decay-'+idx,{title:{text:'IC 衰减',left:'center',textStyle:{fontSize:13}},
    tooltip:{trigger:'axis'},
    grid:{top:50,left:45,right:20,bottom:30},
    xAxis:{type:'category',data:dec.map(x=>x.horizon+'d')},
    yAxis:{type:'value'},
    series:[{type:'bar',data:dec.map(x=>x.IC),itemStyle:{color:'#3498db'}}]});
  // 5. 各档年化
  chart('ann-'+idx,{title:{text:'各档年化收益',left:'center',textStyle:{fontSize:13}},
    tooltip:{trigger:'axis'},
    grid:{top:50,left:50,right:20,bottom:30},
    xAxis:{type:'category',data:annEntries.map(x=>'L'+x[0])},
    yAxis:{type:'value',axisLabel:{formatter:v=>(v*100).toFixed(0)+'%'}},
    series:[{type:'bar',data:annEntries.map(x=>x[1]),
      itemStyle:{color:p=>p.dataIndex>=annEntries.length/2?'#e74c3c':'#27ae60'}}]});
  // 6. 与其他因子相关
  const corr=f.correlations||{};
  const corrEntries=Object.keys(corr).map(k=>[k,corr[k]]).sort((a,b)=>Math.abs(b[1])-Math.abs(a[1])).slice(0,10);
  chart('corr-'+idx,{title:{text:'与其他因子相关 (Top10)',left:'center',textStyle:{fontSize:13}},
    tooltip:{trigger:'axis'},
    grid:{top:50,left:90,right:20,bottom:30},
    xAxis:{type:'value',min:-1,max:1},
    yAxis:{type:'category',data:corrEntries.map(x=>x[0])},
    series:[{type:'bar',data:corrEntries.map(x=>x[1]),
      itemStyle:{color:p=>p.value>=0?'#3498db':'#e74c3c'}}]});
});
// 相关热力图
const cm=DATA.correlation_matrix||{};
const names=Object.keys(cm);
if(names.length>1){
  const heatData=[];
  names.forEach(i=>names.forEach(j=>{
    const v=cm[i]&&cm[i][j]!=null?cm[i][j]:0;
    heatData.push([names.indexOf(j),names.indexOf(i),v]);
  }));
  chart('heatmap',{tooltip:{position:'top'},
    grid:{top:20,left:80,right:20,bottom:60},
    xAxis:{type:'category',data:names,axisLabel:{rotate:45}},
    yAxis:{type:'category',data:names},
    visualMap:{min:-1,max:1,calculable:true,orient:'horizontal',left:'center',bottom:0,
      inRange:{color:['#27ae60','#fff','#e74c3c']}},
    series:[{type:'heatmap',data:heatData,
      label:{show:names.length<=12,formatter:p=>p.value[2].toFixed(2)}}}]});
}
function mkMetric(k,v,c){return '<div class="metric"><div class="k">'+k+'</div><div class="v '+(c||'')+'">'+v+'</div></div>';}
function ma(a,w){const r=[];for(let i=0;i<a.length;i++){let s=0,n=0;for(let j=Math.max(0,i-w+1);j<=i;j++){if(a[j]!=null&&!isNaN(a[j])){s+=a[j];n++;}}r.push(n>0?s/n:null);}return r;}
function chart(id,opt){const el=document.getElementById(id);if(!el)return;echarts.init(el).setOption(opt);}
window.addEventListener('resize',()=>{document.querySelectorAll('.chart,#heatmap').forEach(el=>{const inst=echarts.getInstanceByDom(el);if(inst)inst.resize();});});
</script>
</body>
</html>"""
