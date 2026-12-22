import {accountService} from "../../core/identity/accountService";
import {checkedStory,cdrSanitizeUpload,storyPicture} from "../../core/security/cdr";
import {workspaceRecords} from "../../core/nativeWorkspaceRecords";
export async function sourceImage(file:File){
  const signal=accountService.uploadSignal();
  if(!["image/png","image/jpeg","image/webp"].includes(file.type))throw Error();
  const checked=checkedStory(file)?file:workspaceRecords()?.linuxSites?await storyPicture(file):(await cdrSanitizeUpload(file)).file;
  signal.throwIfAborted();
  const bitmap=await createImageBitmap(checked);
  try{
    signal.throwIfAborted();
    const canvas=document.createElement("canvas"),ratio=Math.min(1,512/Math.max(bitmap.width,bitmap.height));
    canvas.width=Math.max(1,Math.round(bitmap.width*ratio));canvas.height=Math.max(1,Math.round(bitmap.height*ratio));
    const ctx=canvas.getContext("2d");if(!ctx)throw Error();
    ctx.imageSmoothingQuality="high";
    ctx.drawImage(bitmap,0,0,canvas.width,canvas.height);
    return ctx.getImageData(0,0,canvas.width,canvas.height);
  }finally{bitmap.close();}
}
