"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { pageStyles } from "@/components/workspace/page-body";
import {
  ACCOUNTS_QUERY_KEY,
  assignAccountManager,
  createClient,
  createPortalInvitation,
  useAssignableMembers,
  type PortalInvitation,
} from "@/core/accounts";
import { useAuth } from "@/core/auth/AuthProvider";
import { buildInviteLink } from "@/core/invitations/api";
import { cn } from "@/lib/utils";

import {
  EMPTY_WIZARD,
  isStepComplete,
  isStepReachable,
  nextStep,
  validateClientName,
  validateWorkspaceName,
  validateEmail,
  WIZARD_STEP_LABEL,
  WIZARD_STEPS,
  type WizardState,
  type WizardStep,
} from "./accounts-data";

import styles from "./accounts.module.css";

/**
 * New client: create, assign an account manager, connect accounts, invite.
 * Every step calls an existing endpoint. Nothing here emails anyone: the
 * invitation link is shown once for the account manager to send themselves.
 */
export function NewClientWizard({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient();
  const [step, setStep] = useState<WizardStep>("create");
  const [state, setState] = useState<WizardState>(EMPTY_WIZARD);
  const [clientName, setClientName] = useState("");
  // The invitation token lives only in this component's memory.
  const [invitation, setInvitation] = useState<PortalInvitation | null>(null);

  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: ACCOUNTS_QUERY_KEY });

  const advance = () => {
    const next = nextStep(step);
    if (next) setStep(next);
  };

  return (
    <section
      className={cn(styles.sheet, styles.panel)}
      aria-labelledby="new-client-title"
    >
      <div className={styles.panelHead}>
        <h2 id="new-client-title" className="text-lg font-semibold">
          New client
        </h2>
        <Button variant="ghost" size="sm" onClick={onClose}>
          Close
        </Button>
      </div>
      <ol className={styles.steps} aria-label="Steps">
        {WIZARD_STEPS.map((item, index) => (
          <li key={item}>
            <button
              type="button"
              className={styles.stepButton}
              aria-current={item === step ? "step" : undefined}
              data-done={isStepComplete(item, state)}
              disabled={!isStepReachable(item, state)}
              onClick={() => setStep(item)}
            >
              {index + 1}. {WIZARD_STEP_LABEL[item]}
            </button>
          </li>
        ))}
      </ol>

      {step === "create" ? (
        <CreateStep
          name={clientName}
          onName={setClientName}
          clientId={state.clientId}
          onCreated={(clientId) => {
            setState((current) => ({ ...current, clientId }));
            void refresh();
            advance();
          }}
        />
      ) : null}
      {step === "assign" && state.clientId ? (
        <AssignStep
          clientId={state.clientId}
          assignedUserId={state.assignedUserId}
          onAssigned={(userId) => {
            setState((current) => ({ ...current, assignedUserId: userId }));
            void refresh();
            advance();
          }}
        />
      ) : null}
      {step === "connect" && state.clientId ? (
        <ConnectStep
          onContinue={() => {
            setState((current) => ({ ...current, connectAcknowledged: true }));
            advance();
          }}
        />
      ) : null}
      {step === "invite" && state.clientId ? (
        <InviteStep
          clientId={state.clientId}
          defaultName={clientName}
          invitation={invitation}
          onInvited={(created) => {
            setInvitation(created);
            setState((current) => ({ ...current, invitationId: created.id }));
          }}
        />
      ) : null}
    </section>
  );
}

function CreateStep({
  name,
  onName,
  clientId,
  onCreated,
}: {
  name: string;
  onName: (value: string) => void;
  clientId: string | null;
  onCreated: (clientId: string) => void;
}) {
  const fieldId = useId();
  const [touched, setTouched] = useState(false);
  const error = validateClientName(name);
  const create = useMutation({
    mutationFn: () => createClient({ display_name: name.trim() }),
    onSuccess: (client) => onCreated(client.id),
  });
  if (clientId) {
    return (
      <p className={styles.note}>Client created. Continue to the next step.</p>
    );
  }
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        setTouched(true);
        if (!error) create.mutate();
      }}
    >
      <div className={styles.field}>
        <label className={styles.fieldLabel} htmlFor={fieldId}>
          Client name
        </label>
        <Input
          id={fieldId}
          value={name}
          maxLength={255}
          onChange={(event) => onName(event.target.value)}
          aria-invalid={touched && Boolean(error)}
        />
        {touched && error ? <p className={styles.fieldError}>{error}</p> : null}
      </div>
      {create.error ? (
        <p className={styles.fieldError} role="alert">
          {create.error.message}
        </p>
      ) : null}
      <div className={styles.actions}>
        <Button type="submit" disabled={create.isPending}>
          {create.isPending ? "Creating" : "Create client"}
        </Button>
      </div>
    </form>
  );
}

function AssignStep({
  clientId,
  assignedUserId,
  onAssigned,
}: {
  clientId: string;
  assignedUserId: string | null;
  onAssigned: (userId: string) => void;
}) {
  const fieldId = useId();
  const { user } = useAuth();
  const members = useAssignableMembers();
  const [choice, setChoice] = useState<string>("");
  const assign = useMutation({
    mutationFn: (userId: string) => assignAccountManager(clientId, userId),
    onSuccess: (_result, userId) => onAssigned(userId),
  });
  if (assignedUserId) {
    return <p className={styles.note}>Account manager assigned.</p>;
  }
  const selected = choice !== "" ? choice : (user?.id ?? "");
  const roster = members.data ?? null;
  return (
    <div className="flex flex-col gap-3">
      {roster && roster.length > 0 ? (
        <div className={styles.field}>
          <label className={styles.fieldLabel} htmlFor={fieldId}>
            Account manager
          </label>
          <select
            id={fieldId}
            className={styles.select}
            value={selected}
            onChange={(event) => setChoice(event.target.value)}
          >
            {roster.map((member) => (
              <option key={member.user_id} value={member.user_id}>
                {member.email}
                {member.user_id === user?.id ? " (you)" : ""}
              </option>
            ))}
          </select>
        </div>
      ) : (
        <p className={styles.note}>
          {members.isLoading
            ? "Loading the team."
            : "The team list is not available here, so you can assign yourself now and add others from Clients later."}
        </p>
      )}
      {assign.error ? (
        <p className={styles.fieldError} role="alert">
          {assign.error.message}
        </p>
      ) : null}
      <div className={styles.actions}>
        <Button
          disabled={!selected || assign.isPending}
          onClick={() => assign.mutate(selected)}
        >
          {assign.isPending
            ? "Assigning"
            : roster && roster.length > 0
              ? "Assign"
              : "Assign me"}
        </Button>
      </div>
    </div>
  );
}

function ConnectStep({ onContinue }: { onContinue: () => void }) {
  return (
    <div className="flex flex-col gap-3">
      <p className={pageStyles.lede}>
        Ad and lead tracking accounts connect through the existing flows. Report
        connectors bind inside the client&apos;s own workspace, which the
        invitation in the next step creates. After that, switch to the client
        workspace and open Reports &amp; Leads, then Connectors.
      </p>
      <div className={styles.actions}>
        <Button asChild variant="outline">
          <Link href="/workspace/capabilities">Open connected apps</Link>
        </Button>
        <Button asChild variant="outline">
          <Link href="/workspace/reports">Open Reports &amp; Leads</Link>
        </Button>
        <Button onClick={onContinue}>Continue</Button>
      </div>
    </div>
  );
}

function InviteStep({
  clientId,
  defaultName,
  invitation,
  onInvited,
}: {
  clientId: string;
  defaultName: string;
  invitation: PortalInvitation | null;
  onInvited: (invitation: PortalInvitation) => void;
}) {
  const nameId = useId();
  const emailId = useId();
  const [name, setName] = useState(defaultName);
  const [email, setEmail] = useState("");
  const [touched, setTouched] = useState(false);
  const [copied, setCopied] = useState(false);
  const nameError = validateWorkspaceName(name);
  const emailError = validateEmail(email);
  const invite = useMutation({
    mutationFn: () =>
      createPortalInvitation({
        client_id: clientId,
        email: email.trim(),
        name: name.trim(),
      }),
    onSuccess: onInvited,
  });

  if (invitation) {
    const link = buildInviteLink(window.location.origin, invitation.token);
    return (
      <div className="flex flex-col gap-3">
        <p className={pageStyles.lede}>
          Invitation ready for {invitation.email}. Nothing was emailed. Copy
          this private link now and send it yourself; it is shown only once.
        </p>
        <div className={styles.linkBox}>
          <code className={styles.linkValue}>{link}</code>
          <Button
            variant="outline"
            onClick={() => {
              void navigator.clipboard
                .writeText(link)
                .then(() => setCopied(true));
            }}
          >
            {copied ? "Copied" : "Copy link"}
          </Button>
        </div>
        <p className={styles.note}>
          Expires {new Date(invitation.expires_at).toLocaleString()}. The client
          workspace is {invitation.workspace_name}.
        </p>
      </div>
    );
  }

  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        setTouched(true);
        if (!nameError && !emailError) invite.mutate();
      }}
    >
      <div className={styles.field}>
        <label className={styles.fieldLabel} htmlFor={nameId}>
          Client workspace name
        </label>
        <Input
          id={nameId}
          value={name}
          maxLength={256}
          onChange={(event) => setName(event.target.value)}
        />
        {touched && nameError ? (
          <p className={styles.fieldError}>{nameError}</p>
        ) : null}
      </div>
      <div className={styles.field}>
        <label className={styles.fieldLabel} htmlFor={emailId}>
          Client contact email
        </label>
        <Input
          id={emailId}
          type="email"
          value={email}
          maxLength={320}
          onChange={(event) => setEmail(event.target.value)}
        />
        {touched && emailError ? (
          <p className={styles.fieldError}>{emailError}</p>
        ) : null}
      </div>
      {invite.error ? (
        <p className={styles.fieldError} role="alert">
          {invite.error.message}
        </p>
      ) : null}
      <div className={styles.actions}>
        <Button type="submit" disabled={invite.isPending}>
          {invite.isPending ? "Creating" : "Create private link"}
        </Button>
      </div>
      <p className={styles.note}>
        This creates the link only. No email is sent.
      </p>
    </form>
  );
}
