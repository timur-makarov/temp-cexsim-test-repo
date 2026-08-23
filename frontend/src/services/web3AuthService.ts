// Web3Auth Service for Social / Wallet Authentication & Viem EIP-712 Signing

import {
  createWalletClient,
  custom,
  type Account,
  type Hex,
  type TypedDataDomain,
} from 'viem';
import { polygonLaunchpadLocal, RPC_URL } from './accountAbstraction';

export type WalletType = 'web3auth' | 'injected' | 'embedded' | 'none';

export interface Web3AuthUserState {
  address: `0x${string}`;
  walletType: WalletType;
  isConnected: boolean;
  username?: string;
  email?: string;
  profileImage?: string;
}

export class Web3AuthService {
  private static web3authInstance: any = null;
  private static provider: any = null;
  private static currentAccount: Account | null = null;
  private static currentWalletType: WalletType = 'none';
  private static currentUserState: Web3AuthUserState = {
    address: '0x0000000000000000000000000000000000000000',
    walletType: 'none',
    isConnected: false,
  };
  private static listeners: ((state: Web3AuthUserState) => void)[] = [];
  private static initPromise: Promise<void> | null = null;

  public static getProvider(): any {
    return this.provider;
  }

  /**
   * Initialize Web3Auth instance with Polygon / Launchpad chain settings
   */
  public static async init(): Promise<void> {
    if (this.web3authInstance) return;
    if (this.initPromise) return this.initPromise;

    this.initPromise = (async () => {
      if (typeof window === 'undefined') return;

      try {
        const { Web3Auth } = await import('@web3auth/modal');

        const chainConfig = {
          chainNamespace: 'eip155' as const,
          chainId: '0x7a69', // ANVIL (31337)
          rpcTarget: RPC_URL || 'http://localhost:8545',
          displayName: 'Polygon Launchpad Local',
          blockExplorerUrl: 'https://amoy.polygonscan.com',
          ticker: 'POL',
          tickerName: 'POL',
          decimals: 18,
          logo: 'https://cryptologos.cc/logos/polygon-matic-logo.png',
        };

        // Use configured Client ID or fallback
        const clientId =
          (import.meta as any).env?.VITE_WEB3AUTH_CLIENT_ID;

        this.web3authInstance = new Web3Auth({
          clientId,
          web3AuthNetwork: 'sapphire_devnet' as const,
          chains: [chainConfig],
          defaultChainId: '0x7a69',
          uiConfig: {
            appName: 'Makar CEX Sim',
            mode: 'dark',
            theme: {
              primary: '#2962ff',
            },
          },
        });

        if (typeof this.web3authInstance.init === 'function') {
          await this.web3authInstance.init();
        } else if (typeof this.web3authInstance.initModal === 'function') {
          await this.web3authInstance.initModal();
        }

        // Restore previous session if already connected
        const restoredProvider =
          this.web3authInstance.provider || this.web3authInstance.connection?.ethereumProvider;
        if (this.web3authInstance.connected && restoredProvider) {
          await this.setupConnectedSession(restoredProvider, 'web3auth');
        }
      } catch (err) {
        console.warn('Web3Auth init note (local fallback available):', err);
      }
    })();

    return this.initPromise;
  }

  /**
   * Connect via Web3Auth Modal (Google, Discord, Twitter, Email, etc.)
   */
  public static async connect(): Promise<Account | null> {
    await this.init();

    if (!this.web3authInstance) {
      console.warn('Web3Auth not initialized, attempting fallback injected connection');
      return this.connectInjected();
    }

    try {
      const res = await this.web3authInstance.connect();
      const provider =
        res?.ethereumProvider ||
        res?.provider ||
        this.web3authInstance.provider ||
        this.web3authInstance.connection?.ethereumProvider ||
        res;
      if (provider) {
        return await this.setupConnectedSession(provider, 'web3auth');
      }
    } catch (err: any) {
      if (err?.message?.includes('User closed')) {
        console.log('Web3Auth modal closed by user');
      } else {
        console.error('Web3Auth connect error:', err);
      }
    }

    return null;
  }

  /**
   * Connect external Injected / MetaMask wallet
   */
  public static async connectInjected(): Promise<Account | null> {
    if (typeof window !== 'undefined' && (window as any).ethereum) {
      try {
        const injectedProvider = (window as any).ethereum;
        return await this.setupConnectedSession(injectedProvider, 'injected');
      } catch (err) {
        console.warn('Injected wallet connection failed:', err);
      }
    }
    return null;
  }

  /**
   * Ensure provider (MetaMask or Web3Auth) is on the required chainId.
   * If chain is not present in MetaMask, adds it via wallet_addEthereumChain.
   */
  public static async ensureChain(provider: any, targetChainId: number = 31337): Promise<void> {
    if (!provider || typeof provider.request !== 'function') return;

    const chainIdHex = `0x${targetChainId.toString(16)}`;

    if (this.web3authInstance && typeof this.web3authInstance.switchChain === 'function') {
      try {
        await this.web3authInstance.switchChain({ chainId: chainIdHex });
      } catch (e) {
        // web3auth instance switch note
      }
    }

    try {
      await provider.request({
        method: 'wallet_switchEthereumChain',
        params: [{ chainId: chainIdHex }],
      });
    } catch (switchError: any) {
      // Code 4902 means the chain is not recognized/added yet in MetaMask
      const isUnrecognized =
        switchError?.code === 4902 ||
        switchError?.data?.originalError?.code === 4902 ||
        switchError?.message?.includes('4902') ||
        switchError?.message?.includes('Unrecognized chain') ||
        switchError?.message?.includes('wallet_addEthereumChain');

      if (isUnrecognized) {
        try {
          const rpcUrl =
            RPC_URL ||
            (typeof window !== 'undefined'
              ? `${window.location.protocol}//${window.location.hostname}:8545`
              : 'http://localhost:8545');

          await provider.request({
            method: 'wallet_addEthereumChain',
            params: [
              {
                chainId: chainIdHex,
                chainName: 'Polygon Launchpad Local',
                nativeCurrency: {
                  name: 'POL',
                  symbol: 'POL',
                  decimals: 18,
                },
                rpcUrls: [rpcUrl, 'http://localhost:8545', 'http://127.0.0.1:8545'],
                blockExplorerUrls: ['https://amoy.polygonscan.com'],
              },
            ],
          });
        } catch (addError) {
          console.warn('Failed to add chain to wallet:', addError);
        }
      } else {
        console.warn('wallet_switchEthereumChain note:', switchError);
      }
    }
  }

  /**
   * Initialize or derive active user session from EIP-1193 provider
   */
  private static async setupConnectedSession(
    provider: any,
    walletType: WalletType
  ): Promise<Account> {
    this.provider = provider;
    this.currentWalletType = walletType;

    // Ensure wallet is switched to local Anvil / Polygon chain (31337)
    await this.ensureChain(provider, 31337);

    const walletClient = createWalletClient({
      chain: polygonLaunchpadLocal,
      transport: custom(provider),
    });

    const [address] = await walletClient.requestAddresses();
    const formattedAddress = address as `0x${string}`;

    let username: string | undefined = undefined;
    let email: string | undefined = undefined;
    let profileImage: string | undefined = undefined;

    if (this.web3authInstance && walletType === 'web3auth') {
      try {
        const userInfo = await this.web3authInstance.getUserInfo();
        username = userInfo.name || userInfo.verifierId || undefined;
        email = userInfo.email || undefined;
        profileImage = userInfo.profileImage || undefined;
      } catch (e) {
        // User info not critical
      }
    }

    if (!username) {
      username = `trader_${formattedAddress.slice(2, 8).toLowerCase()}`;
    }

    // Viem account adapter for EIP-712 and personal signing
    this.currentAccount = {
      address: formattedAddress,
      type: 'json-rpc',
      signMessage: async ({ message }: { message: any }) => {
        await this.ensureChain(this.provider, 31337);
        return walletClient.signMessage({
          account: formattedAddress,
          message,
        });
      },
      signTypedData: async (typedData: any) => {
        const chainId = typedData?.domain?.chainId ? Number(typedData.domain.chainId) : 31337;
        await this.ensureChain(this.provider, chainId);
        return walletClient.signTypedData({
          account: formattedAddress,
          ...typedData,
        });
      },
      signTransaction: async () => {
        throw new Error('Direct signTransaction not supported; execute UserOperations via AccountAbstractionService');
      },
    } as unknown as Account;

    this.currentUserState = {
      address: formattedAddress,
      walletType,
      isConnected: true,
      username,
      email,
      profileImage,
    };

    this.notifyState();
    return this.currentAccount;
  }

  /**
   * Get the active account signer or fallback
   */
  public static getAccount(): Account | null {
    if (this.currentAccount) {
      return this.currentAccount;
    }
    return null;
  }

  public static getWalletType(): WalletType {
    return this.currentWalletType;
  }

  public static getAddress(): `0x${string}` {
    return this.currentUserState.address;
  }

  public static getState(): Web3AuthUserState {
    return this.currentUserState;
  }

  /**
   * Sign EIP-712 Typed Data for CLOB order placement
   */
  public static async signTypedData(params: {
    domain: TypedDataDomain;
    types: Record<string, unknown>;
    primaryType: string;
    message: Record<string, unknown>;
  }): Promise<Hex> {
    if (!this.currentAccount || !this.currentUserState.isConnected) {
      throw new Error('Wallet not connected. Please log in with Web3Auth.');
    }
    if (!this.currentAccount.signTypedData) {
      throw new Error('Signer account does not support signTypedData');
    }

    const targetChainId = params.domain?.chainId ? Number(params.domain.chainId) : 31337;
    await this.ensureChain(this.provider, targetChainId);

    return this.currentAccount.signTypedData(params as any);
  }

  /**
   * Subscribe to wallet changes
   */
  public static onStateChange(callback: (state: Web3AuthUserState) => void): () => void {
    this.listeners.push(callback);
    callback(this.getState());
    return () => {
      this.listeners = this.listeners.filter((l) => l !== callback);
    };
  }

  /**
   * Disconnect Web3Auth session
   */
  public static async disconnect(): Promise<void> {
    try {
      if (this.web3authInstance && this.web3authInstance.connected) {
        await this.web3authInstance.logout();
      }
    } catch (err) {
      console.warn('Web3Auth logout note:', err);
    }

    this.currentAccount = null;
    this.provider = null;
    this.currentWalletType = 'none';
    this.currentUserState = {
      address: '0x0000000000000000000000000000000000000000',
      walletType: 'none',
      isConnected: false,
    };
    this.notifyState();
  }

  private static notifyState() {
    const state = this.getState();
    for (const listener of this.listeners) {
      try {
        listener(state);
      } catch (err) {
        console.error('Wallet state listener error:', err);
      }
    }
  }
}
