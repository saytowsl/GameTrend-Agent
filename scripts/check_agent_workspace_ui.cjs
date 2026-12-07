/* Actual localhost UI checks: Rule Agent + existing SQLite; no model API calls. */
const {chromium}=require('/Users/wsl/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const fs=require('fs');
const path=require('path');
const crypto=require('crypto');

(async()=>{
  const output=process.argv[2] || '/private/tmp/gametrend-agent-ui';
  const base=process.argv[3] || 'http://127.0.0.1:8510';
  fs.mkdirSync(output,{recursive:true});
  const db=path.resolve(__dirname,'../data/gametrend.db');
  const hash=()=>crypto.createHash('sha256').update(fs.readFileSync(db)).digest('hex');
  const audit={startedAt:new Date().toISOString(),mode:'rule',observedLLMDecisionRequests:[],databaseBefore:hash(),javascriptErrors:[],screenshots:[],checks:[]};
  const browser=await chromium.launch({channel:'msedge',headless:true});
  const page=await browser.newPage({viewport:{width:1440,height:1000},deviceScaleFactor:1});
  page.on('pageerror',error=>audit.javascriptErrors.push(error.name));
  async function screenshot(name){await page.screenshot({path:path.join(output,name),animations:'disabled'});audit.screenshots.push(name);}
  async function observedRequests(){
    const metric=page.getByTestId('stMetric').filter({hasText:'LLM 决策请求数'});
    const value=await metric.getByTestId('stMetricValue').innerText();
    if(value!=='0')throw Error('Rule mode reported unexpected model requests: '+value);
    audit.observedLLMDecisionRequests.push(Number(value));
  }
  async function noOverflow(name){
    const dimensions=await page.evaluate(()=>({client:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth}));
    if(dimensions.scroll>dimensions.client+2)throw Error('Horizontal overflow: '+name);
    audit.checks.push({name,horizontalOverflow:false,viewport:page.viewportSize()});
  }
  try{
    await page.goto(base+'/?page=agent');
    await page.getByText('从游戏动态，到有据可查的行动。',{exact:true}).waitFor({timeout:30000});
    const checkbox=page.getByRole('checkbox',{name:'使用 LLM 规划工具与生成报告',exact:true});
    if(await checkbox.isChecked())throw Error('Unexpected automatic LLM opt-in');
    await screenshot('01-workspace-1440.png');
    await noOverflow('landing-1440');
    await page.getByRole('button',{name:'跨游戏比较 ↗',exact:true}).click();
    const input=page.getByPlaceholder('输入游戏、时间窗口和分析目标…');
    await page.waitForFunction(()=>document.querySelector('textarea[placeholder="输入游戏、时间窗口和分析目标…"]')?.value.includes('比较 CS2 和 Dota 2'));
    if(await page.getByText('任务执行结果',{exact:true}).count())throw Error('Example button executed instead of filling');
    audit.checks.push({name:'example-fills-without-executing',passed:true});
    await input.fill('分析 CS2 最近30天热点，并给出三个内容运营建议。');
    await input.press('Enter');
    await page.getByText('任务执行结果',{exact:true}).waitFor({timeout:30000});
    await page.getByText('运营假设 01 · 待验证',{exact:true}).waitFor({timeout:30000});
    await observedRequests();
    await page.getByText('任务执行结果',{exact:true}).scrollIntoViewIfNeeded();
    await screenshot('02-execution-1440.png');
    await noOverflow('result-1440');
    await page.getByText(/执行轨迹 · \d+ 次工具尝试/).click();
    await page.waitForFunction(()=>[...document.querySelectorAll('[data-testid="stExpander"]')].some(el=>el.textContent.includes('执行轨迹 ·')&&el.getBoundingClientRect().height>250));
    await page.locator('.agent-step').first().evaluate(el=>el.scrollIntoView({block:'center'}));
    await screenshot('07-tool-timeline-1440.png');
    await page.getByText(/执行轨迹 · \d+ 次工具尝试/).click();
    await page.getByText(/证据中心 · \d+ 条原始记录/).click();
    await page.waitForFunction(()=>[...document.querySelectorAll('[data-testid="stExpander"]')].some(el=>el.textContent.includes('证据中心 ·')&&el.getBoundingClientRect().height>500));
    await page.locator('.agent-evidence-title').first().evaluate(el=>{
      el.scrollIntoView({block:'start'});
      const main=el.closest('[data-testid="stMain"]');
      if(main)main.scrollTop=Math.max(0,main.scrollTop-90);
    });
    await screenshot('03-evidence-1440.png');
    audit.checks.push({name:'actual-evidence-cards',count:await page.getByRole('link',{name:'打开原始来源 ↗',exact:true}).count()});
    await page.getByText(/证据中心 · \d+ 条原始记录/).click();
    await page.locator('.agent-section').filter({hasText:'分析报告'}).scrollIntoViewIfNeeded();
    await screenshot('04-report-1440.png');
    await page.setViewportSize({width:1280,height:800});
    await page.getByText('任务执行结果',{exact:true}).scrollIntoViewIfNeeded();
    await screenshot('05-execution-1280.png');
    await noOverflow('result-1280');
    await page.getByRole('button',{name:'清空 Agent 对话',exact:true}).click();
    await page.getByText('从游戏动态，到有据可查的行动。',{exact:true}).waitFor();
    await input.fill('分析 CS2 最近7天的真实玩家反馈和痛点，没有真实评论请明确说明。');
    await input.press('Enter');
    await page.getByText('本次任务未获得可引用证据，当前不发布未经支持的事实结论。',{exact:true}).waitFor({timeout:30000});
    await observedRequests();
    await page.getByText('任务执行结果',{exact:true}).scrollIntoViewIfNeeded();
    await screenshot('06-insufficient-data-1280.png');
    await page.getByText('本次任务未获得可引用证据，当前不发布未经支持的事实结论。',{exact:true}).evaluate(el=>el.scrollIntoView({block:'center'}));
    await screenshot('08-empty-evidence-1280.png');
    audit.checks.push({name:'actual-empty-player-evidence',passed:true});
    await page.getByRole('button',{name:'清空 Agent 对话',exact:true}).click();
    await page.getByText('从游戏动态，到有据可查的行动。',{exact:true}).waitFor();
    await input.fill('查询 CS2 最近30天新闻，并列出原始来源。');
    await input.press('Enter');
    await page.getByText('任务执行结果',{exact:true}).waitFor({timeout:30000});
    await observedRequests();
    await page.getByText('任务执行结果',{exact:true}).evaluate(el=>el.scrollIntoView({block:'center'}));
    await screenshot('09-success-1280.png');
    audit.checks.push({name:'actual-news-task-success',status:await page.locator('.agent-result-heading .agent-badge').last().innerText()});
    for(const slug of ['overview','news','steam','community','collect','hotspots','trends','insights','growth']){
      await page.goto(base+'/?page='+slug);
      await page.locator('[data-testid="stMain"] h2').first().waitFor({timeout:30000});
      await page.getByRole('button',{name:'刷新数据',exact:true}).waitFor();
      const exceptions=await page.getByTestId('stException').count();
      if(exceptions)throw Error('Page exception: '+slug);
      audit.checks.push({name:'existing-page-'+slug,exceptions});
    }
    audit.databaseAfter=hash();
    audit.databaseUnchanged=audit.databaseBefore===audit.databaseAfter;
    audit.actualDecisionRequests=audit.observedLLMDecisionRequests.reduce((sum,value)=>sum+value,0);
    if(!audit.databaseUnchanged)throw Error('Production SQLite changed');
    if(audit.javascriptErrors.length)throw Error('Unhandled JavaScript errors');
    audit.status='passed';
  }catch(error){audit.status='failed';audit.error=String(error.message);process.exitCode=1;}
  finally{
    audit.finishedAt=new Date().toISOString();
    fs.writeFileSync(path.join(output,'browser-checks.json'),JSON.stringify(audit,null,2));
    console.log(JSON.stringify(audit,null,2));
    await browser.close();
  }
})();
