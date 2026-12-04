import {flushSessions} from './sessionStore.mjs';
const writers=new Set();
export function beforeClose(writer){writers.add(writer);return()=>writers.delete(writer);}
export async function saveBeforeClose(){for(const writer of [...writers])await writer();await flushSessions();}
export function connectCloseGuard(){return window.epub.onBeforeClose(saveBeforeClose);}
