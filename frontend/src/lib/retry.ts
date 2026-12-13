/**
 * Loads a part of the UI that comes as its own file, trying again after a short wait.
 * Found in CI: starting a run made Docker change the machine's network, Chrome aborted the
 * requests in flight (net::ERR_NETWORK_CHANGED), and the half-loaded code editor failed.
 */
export async function importWithRetry<T>(load: () => Promise<T>, tries = 3, wait = 500): Promise<T> {
  for (let attempt = 1; ; attempt++) {
    try {
      return await load()
    } catch (error) {
      if (attempt >= tries) throw error
      await new Promise((resolve) => setTimeout(resolve, wait * attempt))
    }
  }
}
