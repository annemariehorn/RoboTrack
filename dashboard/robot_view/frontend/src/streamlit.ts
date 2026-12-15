// Minimal Streamlit custom-component protocol (the same messages streamlit-component-lib sends),
// written out so the component has no runtime dependencies.

type Message = { type: string; [key: string]: unknown };

function send(message: Message): void {
  window.parent.postMessage({ isStreamlitMessage: true, ...message }, "*");
}

export function onRender<T>(callback: (args: T) => void): void {
  window.addEventListener("message", (event: MessageEvent) => {
    const data = event.data as { type?: string; args?: T } | null;
    if (data?.type === "streamlit:render" && data.args) callback(data.args);
  });
  send({ type: "streamlit:componentReady", apiVersion: 1 });
}

export function setFrameHeight(height: number): void {
  send({ type: "streamlit:setFrameHeight", height: Math.ceil(height) });
}

export function setComponentValue(value: unknown): void {
  send({ type: "streamlit:setComponentValue", value, dataType: "json" });
}
