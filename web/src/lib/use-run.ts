import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { ApiError, get } from "./api";
import { addEvent, deriveRun, type RunView } from "./run-view";
import { EVENT_TYPES, type RunDetail, type RunEvent } from "./types";

export type StreamState = "connecting" | "live" | "reconnecting" | "closed";

const RETRY_MS = 2000;

export function useRun(id: string) {
  const [detail, setDetail] = useState<RunDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [events, push] = useReducer(addEvent, []);
  const [stream, setStream] = useState<StreamState>("connecting");

  const [missing, setMissing] = useState(false);
  const latest = useRef(0);
  const reload = useCallback(() => {
    const request = ++latest.current;
    get<RunDetail>(`runs/${encodeURIComponent(id)}`).then(
      (next) => {
        // An older response must not overwrite a newer one.
        if (request !== latest.current) return;
        setDetail(next);
        setError(null);
      },
      (e: Error) => {
        if (e instanceof ApiError && e.status === 404) setMissing(true);
        setError(e.message);
      },
    );
  }, [id]);

  useEffect(() => {
    if (missing) return;
    let source: EventSource;
    let retry: ReturnType<typeof setTimeout>;
    const connect = () => {
      source = new EventSource(`/api/runs/${encodeURIComponent(id)}/events`);
      source.onopen = () => setStream("live");
      source.onerror = () => {
        setStream("reconnecting");
        // The browser retries dropped connections itself, sending Last-Event-ID. It gives
        // up on an error response, so that case is retried here.
        if (source.readyState === EventSource.CLOSED) {
          retry = setTimeout(connect, RETRY_MS);
          // The error carries no status; fetching the run shows whether it still exists.
          reload();
        }
      };
      for (const type of EVENT_TYPES) {
        source.addEventListener(type, (message) => {
          // A connection failure also arrives as an "error" event; ours all carry data.
          push(JSON.parse((message as MessageEvent<string>).data) as RunEvent);
          if (type === "done") {
            source.close();
            setStream("closed");
          }
        });
      }
    };
    connect();
    return () => {
      clearTimeout(retry);
      source.close();
    };
  }, [id, missing, reload]);

  // The trace, cost and commit are not sent as events, so fetch them again as the run moves on.
  const milestone = events.findLast(
    (e) => e.type === "node" || e.type === "status" || e.type === "done",
  )?.seq;
  useEffect(reload, [reload, milestone]);

  const view: RunView | null = useMemo(
    () => (detail ? deriveRun(detail, events) : null),
    [detail, events],
  );

  return { detail, view, stream, error, missing, reload };
}
