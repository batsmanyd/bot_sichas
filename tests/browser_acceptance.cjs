const assert=require('node:assert/strict');
const {chromium}=require('playwright');
(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_EXECUTABLE,args:['--no-sandbox']});
  const base='http://127.0.0.1:'+(process.env.ACCEPTANCE_PORT||'8095'), errors=[];
  async function pageFor(user){
    const context=await browser.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true,timezoneId:'UTC',
      geolocation:{latitude:53.9023,longitude:27.5619},permissions:['geolocation']});
    assert.equal((await context.request.post(base+'/auth/test',{data:{user}})).status(),200);
    const page=await context.newPage();
    page.on('pageerror',error=>errors.push(error.message));
    await page.route('**/*',route=>new URL(route.request().url()).hostname==='127.0.0.1'?route.continue():route.abort());
    await page.goto(base+'/',{waitUntil:'domcontentloaded'});
    return page;
  }
  async function tasks(page, scope='mine'){
    await page.goto(base+'/',{waitUntil:'domcontentloaded'});
    await page.locator('#taskWorkspace').waitFor();
    if(scope==='available')await page.locator('#taskShowAvailable').click();
  }
  try{
    const [owner, worker, admin]=await Promise.all(['991','992','993'].map(pageFor));
    const dashboard=await admin.context().newPage();
    dashboard.on('pageerror',error=>errors.push(error.message));
    await dashboard.goto(base+'/admin');
    await dashboard.locator('#launchAdmin summary').click();
    await dashboard.locator('#moduleForm [name=notifications]').and(dashboard.locator(':checked')).waitFor();
    await dashboard.locator('#moduleForm [name=notifications]').uncheck();
    await dashboard.getByRole('button',{name:'Сохранить разделы'}).click();
    await dashboard.locator('#launchStatus').getByText('Сохранено').waitFor();
    assert.equal((await (await owner.request.get(base+'/api/session')).json()).modules.notifications,false);
    await dashboard.close();
    await tasks(owner);
    await owner.locator('#privateTasksDialog details:has(#privateTaskForm) > summary').click();
    for(const [field,value] of Object.entries({title:'Проверочная редактура',description:'Безопасное дистанционное оформление текста',budget:35})){
      await owner.locator('#privateTaskForm [name='+field+']').fill(String(value));
    }
    await owner.locator('#taskAmountPreview').getByText(/Исполнителю.*комиссия.*всего заказчику/).waitFor();
    await owner.getByRole('button',{name:'Отправить на модерацию'}).click();
    await owner.getByText('На проверке',{exact:true}).waitFor();
    await admin.goto(base+'/?manage=tasks',{waitUntil:'domcontentloaded'});
    await admin.getByRole('button',{name:'Одобрить',exact:true}).click();
    await admin.getByText('Одобрено',{exact:true}).waitFor();
    await tasks(worker,'available');
    await worker.getByRole('button',{name:'Откликнуться',exact:true}).click();
    await worker.getByRole('button',{name:'Отозвать отклик',exact:true}).click();
    await worker.getByRole('button',{name:'Откликнуться',exact:true}).click();
    await worker.getByRole('button',{name:'Отозвать отклик',exact:true}).waitFor();
    await tasks(owner);
    await owner.getByRole('button',{name:/Назначить/}).click();
    await owner.getByText('Назначено',{exact:true}).waitFor();
    await tasks(worker);
    await worker.getByRole('button',{name:'Отправить результат'}).click();
    await worker.locator('#taskResultForm textarea').fill('Исправления готовы');
    await worker.getByRole('button',{name:'Передать результат'}).click();
    await worker.getByText('Результат отправлен',{exact:true}).waitFor();
    await tasks(owner);
    await owner.getByRole('button',{name:'Принять результат'}).click();
    await owner.getByText('Принято',{exact:true}).waitFor();
    for(const page of [owner, worker, admin])await page.locator('#taskBack').click();
    console.log('Browser: task creation → independent approval → application → assignment → delivery → acceptance.');
    assert.deepEqual(errors,[]);
  }finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
