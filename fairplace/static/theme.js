/* Apply the saved theme before rendering to avoid a bright flash. */
(() => {
  'use strict';
  const key='fairplace-theme';
  const system=window.matchMedia('(prefers-color-scheme: dark)');
  let preference=null;
  try {preference=localStorage.getItem(key);} catch (_) {}
  if(!['light','dark'].includes(preference))preference=null;
  function apply(theme){
    document.documentElement.dataset.theme=theme;
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content',theme==='dark'?'#101b18':'#123f36');
    const button=document.getElementById('theme-toggle');
    if(button){
      const dark=theme==='dark';
      button.setAttribute('aria-pressed',String(dark));
      button.setAttribute('aria-label',dark?'Switch to light mode':'Switch to dark mode');
      button.querySelector('span').textContent=dark?'Light mode':'Dark mode';
    }
  }
  apply(preference || (system.matches?'dark':'light'));
  document.addEventListener('DOMContentLoaded',()=>{
    apply(document.documentElement.dataset.theme);
    document.getElementById('theme-toggle')?.addEventListener('click',()=>{
      preference=document.documentElement.dataset.theme==='dark'?'light':'dark';
      try {localStorage.setItem(key,preference);} catch (_) {}
      apply(preference);
    });
  });
  system.addEventListener('change',event=>{if(!preference)apply(event.matches?'dark':'light');});
  window.addEventListener('storage',event=>{
    if(event.key!==key)return;
    preference=['light','dark'].includes(event.newValue)?event.newValue:null;
    apply(preference || (system.matches?'dark':'light'));
  });
})();
