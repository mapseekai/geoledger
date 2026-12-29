"use client";
import { FieldGroup, Field, FieldLabel, FieldDescription } from "./ui/field";
import {
  InputGroup,
  InputGroupInput,
  InputGroupAddon,
  InputGroupButton,
} from "./ui/input-group";
import { validatePasswordForm, passwordError } from "@/lib/password";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "./ui/tabs";
import { send } from "@/lib/browser-api";
import { ArrowRight, Eye, EyeOff } from "lucide-react";
import { useState, type SubmitEvent } from "react";
import { Brand } from "./brand";
import { ErrorBox, Tip } from "./common";

function SurveyMap() {
  return (
    <svg
      data-layout="survey-map"
      viewBox="0 0 680 820"
      preserveAspectRatio="xMidYMid slice"
      aria-hidden="true"
    >
      <defs>
        <pattern id="grid" width="80" height="80" patternUnits="userSpaceOnUse">
          <path
            d="M80 0H0V80"
            fill="none"
            stroke="currentColor"
            strokeOpacity=".16"
          />
          <path
            d="M0 5V0H5M75 0H80V5M0 75V80H5M75 80H80V75"
            fill="none"
            stroke="currentColor"
            strokeOpacity=".5"
          />
        </pattern>
        <pattern
          id="parcels"
          width="154"
          height="112"
          patternUnits="userSpaceOnUse"
          patternTransform="rotate(-28)"
        >
          <path
            d="M2 2H69V35H2ZM73 2H152V35H73ZM2 39H42V110H2ZM46 39H112V72H46ZM46 76H112V110H46ZM116 39H152V110H116Z"
            fill="currentColor"
            fillOpacity=".06"
            stroke="currentColor"
            strokeOpacity=".24"
          />
        </pattern>
        <path
          id="channel"
          d="M-95 630 C80 655 104 506 216 449 S465 480 513 295 S647 201 752 56"
        />
      </defs>
      <path
        d="M0 190 180 76 388 154 453 86 680 0V820H0Z"
        fill="url(#parcels)"
      />
      <path
        d="M-20 398 154 309 342 342 490 210 666 225 712 177 M-20 716 182 638 410 646 642 524 715 527 M-20 180 177 553 202 839 M301 -50 557 460 738 634"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeOpacity=".5"
      />
      <g fill="none">
        <use href="#channel" stroke="currentColor" strokeWidth="48" />
        <use href="#channel" stroke="var(--nav-bg)" strokeWidth="46" />
        <use
          href="#channel"
          stroke="currentColor"
          strokeWidth="43"
          strokeOpacity=".23"
        />
        <path
          d="M-50 555 C98 562 89 411 234 383 S395 378 455 244 L587 -30 M366 850 325 590 425 529 545 511 714 380"
          stroke="currentColor"
          strokeOpacity=".65"
          strokeWidth="2"
        />
      </g>
      <rect width="680" height="820" fill="url(#grid)" />
      <g stroke="var(--brand)" strokeWidth="2">
        <path
          d="m238 401 97-52 57 106-98 52Z"
          fill="var(--brand)"
          fillOpacity=".15"
        />
        <path d="m238 401 73-79 81 133" fill="none" strokeDasharray="5 5" />
        {[
          [238, 401],
          [335, 349],
          [392, 455],
          [294, 507],
        ].map(([x, y]) => (
          <circle key={x} cx={x} cy={y} r="5" fill="var(--nav-bg)" />
        ))}
      </g>
    </svg>
  );
}

export function Login({ expired }: { expired: boolean }) {
  const [mode, setMode] = useState<"password" | "key">("password");
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(expired ? "登录已过期，请重新登录。" : "");
  async function login(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!validatePasswordForm(event.currentTarget)) return;
    setBusy(true);
    setError("");
    const form = event.currentTarget;
    const fields = new FormData(form);
    const result = await send<{ user: { must_change_password: boolean } }>(
      "/api/session",
      "POST",
      mode === "key"
        ? { api_key: String(fields.get("api_key") ?? "").trim() }
        : {
            username: String(fields.get("username") ?? ""),
            password: String(fields.get("password") ?? ""),
          },
    );
    form.reset();
    window.location.replace(
      result.user.must_change_password ? "/password" : "/projects",
    );
  }
  return (
    <main className="login-page">
      <div data-layout="login-atlas">
        <SurveyMap />
        <Brand caption="空间数据版本控制" />
        <div data-layout="map-legend" aria-hidden="true">
          <span>地块边界</span>
          <span>上一版本</span>
        </div>
      </div>
      <section className="login-panel">
        <form
          className="login-form"
          onSubmit={(event) => {
            login(event).catch((reason: unknown) => {
              setBusy(false);
              setError(reason instanceof Error ? reason.message : "登录失败");
            });
          }}
        >
          <div className="mobile-brand">
            <Brand caption="空间数据版本控制" />
          </div>
          <h1>登录控制台</h1>
          <Tabs
            value={mode}
            onValueChange={(value) => {
              setMode(value === "key" ? "key" : "password");
              setShow(false);
              setError("");
            }}
          >
            <TabsList activateOnFocus aria-label="登录方式" className="w-full">
              <TabsTrigger value="password" disabled={busy}>
                密码登录
              </TabsTrigger>
              <TabsTrigger value="key" disabled={busy}>
                API Key 登录
              </TabsTrigger>
            </TabsList>
            {(["password", "key"] as const).map((loginMode) => (
              <TabsContent key={loginMode} value={loginMode}>
                <FieldGroup>
                  {loginMode === "password" && (
                    <Field>
                      <FieldLabel required htmlFor="username">
                        用户名
                      </FieldLabel>
                      <Input
                        id="username"
                        name="username"
                        autoComplete="username"
                        required
                        maxLength={128}
                        disabled={busy}
                      />
                    </Field>
                  )}
                  <Field>
                    <FieldLabel required htmlFor={loginMode}>
                      {loginMode === "password" ? "密码" : "API Key"}
                    </FieldLabel>
                    <InputGroup>
                      <InputGroupInput
                        data-password-min={1}
                        onInput={(event) =>
                          event.currentTarget.setCustomValidity(
                            passwordError(event.currentTarget.value, 1),
                          )
                        }
                        key={loginMode}
                        id={loginMode}
                        name={loginMode === "password" ? "password" : "api_key"}
                        type={show ? "text" : "password"}
                        autoComplete={
                          loginMode === "password" ? "current-password" : "off"
                        }
                        required
                        placeholder={
                          loginMode === "password" ? "输入密码" : "glk_…"
                        }
                        disabled={busy}
                      />
                      <InputGroupAddon align="inline-end">
                        <Tip label={show ? "隐藏凭证" : "显示凭证"}>
                          <InputGroupButton
                            type="button"
                            variant="ghost"
                            size="icon-sm"
                            aria-label={show ? "隐藏凭证" : "显示凭证"}
                            onClick={() => setShow(!show)}
                          >
                            {show ? <EyeOff /> : <Eye />}
                          </InputGroupButton>
                        </Tip>
                      </InputGroupAddon>
                    </InputGroup>
                  </Field>
                  {loginMode === "password" && (
                    <FieldDescription>密码：UTF-8 1–1024 字节</FieldDescription>
                  )}
                </FieldGroup>
              </TabsContent>
            ))}
          </Tabs>
          <ErrorBox message={error} />
          <Button size="lg" disabled={busy} type="submit">
            {busy ? "正在连接…" : "进入控制台"}
            <ArrowRight />
          </Button>
        </form>
      </section>
    </main>
  );
}
