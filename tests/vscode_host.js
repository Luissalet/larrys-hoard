// Test double for the editor APIs. The extension, HTTP bridge and git worker run unchanged.
const Module = require("node:module");
const fs = require("node:fs");
const mockRepo = process.argv[2];
const commands = new Map();
let tokenSourceCount = 0;
const model = {
  name:"Modelo de prueba", vendor:"copilot", id:"test-only", maxInputTokens:100000,
  countTokens:async m=>m.content.length,
  sendRequest:async messages=>{
    const prompt=messages[0].content;
    if(process.env.RELEVO_TEST_METER) fs.appendFileSync(process.env.RELEVO_TEST_METER, String(prompt.length)+"\n");
    let result;
    if(prompt.includes("Choose at most")) result={read:["totals.py"],new:[]};
    else if(prompt.includes("Review only.")) result={summary:"Sin defectos en el caso de muestra.",verdict:"APPROVE"};
    else result={summary:"Incluido el último elemento.",commit:"Include the last item",edits:[{path:"totals.py",before:"sum(items[:-1])",after:"sum(items)"}]};
    return {text:(async function*(){yield JSON.stringify(result);})()};
  }
};
const mock = {
  workspace:{isTrusted:true,workspaceFolders:[{name:"demo",uri:{scheme:"file",fsPath:mockRepo}}],
    getConfiguration:()=>({get:()=>fs.existsSync(process.env.RELEVO_TEST_BUDGET || "") ? Number(fs.readFileSync(process.env.RELEVO_TEST_BUDGET,"utf8")) : 0})},
  lm:{selectChatModels:async filter=>filter.vendor==="copilot"?[model]:[]},
  window:{
    showQuickPick:async list=>list[0], showInformationMessage:()=>{},showErrorMessage:m=>{throw Error(m);},
    createStatusBarItem:()=>({show(){},dispose(){}}),
    withProgress:async(options,callback)=>callback({}, {onCancellationRequested:()=>({dispose(){}})})
  },
  CancellationTokenSource: class {constructor(){tokenSourceCount++;this.token={};} cancel(){this.token.isCancellationRequested=true;}dispose(){}},
  StatusBarAlignment:{Left:1}, ProgressLocation:{Notification:15}, LanguageModelChatMessage:{User:content=>({content})},
  commands:{registerCommand:(name,fn)=>{commands.set(name,fn);return {dispose(){}};}}
};
const original=Module._load;
Module._load=function(id,...rest){return id==="vscode"?mock:original.call(this,id,...rest);};
const extension=require("../relevo/copilot/extension/extension.js");
(async()=>{
  extension.activate({subscriptions:[]});
  await commands.get("relevo.connect")();
  process.stdout.write("CONNECTED\n");
  process.stdin.resume();
  process.stdin.on("data",async()=>{await extension.deactivate(); process.exit(0);});
})().catch(e=>{process.stderr.write(String(e));process.exit(1);});

