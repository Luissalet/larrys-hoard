"use strict";
const vscode = require("vscode");
const path = require("node:path");
const fs = require("node:fs/promises");
const os = require("node:os");
const {execFile} = require("node:child_process");
const {promisify} = require("node:util");
const {listen} = require("./bridge");
const git = promisify(execFile);
let connection;
let status;

async function disconnect() {
  if (connection) await connection.close();
  connection = undefined;
  if (status) { status.text = "$(plug) Larry's Hoard"; status.tooltip = "Conectar modelo de GitHub Copilot"; }
}
async function connect() {
  if (!vscode.workspace.isTrusted) throw new Error("Abre un repositorio de confianza en VS Code.");
  const folders = (vscode.workspace.workspaceFolders || []).filter(f => f.uri.scheme === "file");
  if (!folders.length) throw new Error("Abre la carpeta del repositorio en esta ventana.");
  const folder = folders.length === 1 ? folders[0] : await vscode.window.showWorkspaceFolderPick();
  if (!folder) return;
  const cwd = folder.uri.fsPath;
  const {stdout} = await git("git",["rev-parse","--path-format=absolute","--git-common-dir"],{cwd,windowsHide:true});
  const dir = await fs.realpath(path.resolve(cwd,stdout.trim()));
  const models = await vscode.lm.selectChatModels({vendor:"copilot"});
  if (!models.length) throw new Error("GitHub Copilot no ofrece modelos en esta ventana. Comprueba la cuenta y el acceso empresarial.");
  const pick = await vscode.window.showQuickPick(models.map(model=>({label:model.name,description:model.id,model})),
    {title:"Larry's Hoard · Modelo para " + folder.name,placeHolder:"Los encargos de este repositorio utilizarán el modelo elegido"});
  if (!pick) return;
  const model = pick.model;
  // The user gesture permits the native Copilot consent dialog, also on the first turn.
  const permission = vscode.lm.canSendRequest ? vscode.lm.canSendRequest(model) : undefined;
  if (permission === false) throw new Error("El editor ha denegado a Larry's Hoard el acceso a este modelo.");
  await disconnect();
  const registry = path.join(os.homedir(),".relevo","copilot");
  const budget = () => vscode.workspace.getConfiguration("relevo", folder.uri).get("inputTokenBudget", 0);
  const count = prompt => model.countTokens(vscode.LanguageModelChatMessage.User(prompt));
  connection = await listen({dir,registry,model,budget,count,complete:async(prompt,signal,spent)=>{
    const token = new vscode.CancellationTokenSource();
    const cancel=()=>token.cancel();
    signal.addEventListener("abort",cancel,{once:true});
    if(signal.aborted) token.cancel();
    try {
      const message = vscode.LanguageModelChatMessage.User(prompt);
      const inputTokens = await model.countTokens(message,token.token);
      if (inputTokens > model.maxInputTokens) throw new Error("El encargo excede el contexto del modelo elegido.");
      const limit = budget();
      if (limit > 0) {
        if (!Number.isSafeInteger(spent) || spent < 0) throw new Error("Actualiza el puesto de Larry's Hoard para aplicar el presupuesto del editor.");
        if (spent + inputTokens > limit) throw new Error(`Presupuesto del turno: ${spent} tokens de entrada ya utilizados y ${inputTokens} para esta petición. Límite ${limit}. Reduce el contexto o cambia Larry's Hoard: Input Token Budget en VS Code.`);
      }
      return await vscode.window.withProgress({location:vscode.ProgressLocation.Notification,title:"Larry's Hoard · "+model.name,cancellable:true},
        async(_,userToken)=>{
          const hook=userToken.onCancellationRequested(cancel);
          try {
            const response=await model.sendRequest([message],{},token.token);
            let text="";
            for await(const part of response.text) {
              text+=part;
              if(Buffer.byteLength(text)>190000){cancel();throw new Error("La respuesta excede el límite de la edición.");}
            }
            if(token.token.isCancellationRequested)throw new Error("Turno cancelado.");
            return {text,inputTokens};
          } finally { hook.dispose(); }
        });
    } finally { signal.removeEventListener("abort",cancel); token.dispose(); }
  }});
  status.text="$(plug) Larry's Hoard · " + model.name;
  status.tooltip="Modelo conectado a "+folder.name+". Pulsa para elegir otro.";
  vscode.window.showInformationMessage("Larry's Hoard conectado a "+model.name+" para "+folder.name+".");
}
function activate(context) {
  status=vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left,20);
  status.text="$(plug) Larry's Hoard"; status.command="relevo.connect"; status.show();
  context.subscriptions.push(status,
    vscode.commands.registerCommand("relevo.connect",async()=>{try {await connect();}catch(e){vscode.window.showErrorMessage("Larry's Hoard · "+e.message);}}),
    vscode.commands.registerCommand("relevo.disconnect",disconnect));
}
module.exports={activate,deactivate:disconnect};

