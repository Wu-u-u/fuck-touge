/** 今日观看计时的纯判定；只算真实推进的视频时间，跳转/缓冲/隐藏帧不算。 */
export interface WatchTick {
  paused: boolean;
  readyState: number;
  visible: boolean;
  current: number;
  last: number;
}

export const watchAdvanced = (t: WatchTick): boolean =>
  !t.paused
  && t.readyState >= 2
  && t.visible
  && t.current > t.last + 0.01
  && t.current - t.last < 5;
