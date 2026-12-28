import React from 'react';

type ViewErrorBoundaryProps = {
  children: React.ReactNode;
};

type ViewErrorBoundaryState = {
  failed: boolean;
};

// Views other than Live are separate chunks. If one cannot be fetched (offline,
// or the app was redeployed and the old chunk is gone) keep the shell up and say
// so instead of unmounting the whole app. App keys it by view, so switching to
// another view clears the error.
export class ViewErrorBoundary extends React.Component<ViewErrorBoundaryProps, ViewErrorBoundaryState> {
  state: ViewErrorBoundaryState = { failed: false };

  static getDerivedStateFromError(): ViewErrorBoundaryState {
    return { failed: true };
  }

  componentDidCatch(error: unknown) {
    console.error('View failed to load or render', error);
  }

  render() {
    if (this.state.failed) {
      return (
        <div className="alert error" role="alert">
          This view could not be loaded. Reload the page to try again.
        </div>
      );
    }
    return this.props.children;
  }
}
