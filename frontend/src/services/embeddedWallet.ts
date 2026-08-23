// Embedded / Web3Auth Wallet Bridge & Signer Manager

import {
  type Account,
  type Hex,
  type TypedDataDomain,
} from 'viem';
import { Web3AuthService, type WalletType, type Web3AuthUserState } from './web3AuthService';

export type { WalletType };

export interface EmbeddedWalletState {
  address: `0x${string}`;
  walletType: WalletType;
  isConnected: boolean;
  username?: string;
  email?: string;
  profileImage?: string;
}

/**
 * EmbeddedWalletService acts as the primary wallet bridge, routing through Web3AuthService.
 */
export class EmbeddedWalletService {
  public static async connectWeb3Auth(): Promise<Account | null> {
    return Web3AuthService.connect();
  }

  public static async connectInjected(): Promise<Account | null> {
    return Web3AuthService.connectInjected();
  }

  public static getAccount(): Account | null {
    return Web3AuthService.getAccount();
  }

  public static getWalletType(): WalletType {
    return Web3AuthService.getWalletType();
  }

  public static getAddress(): `0x${string}` {
    return Web3AuthService.getAddress();
  }

  public static getState(): EmbeddedWalletState {
    const s = Web3AuthService.getState();
    return {
      address: s.address,
      walletType: s.walletType,
      isConnected: s.isConnected,
      username: s.username,
      email: s.email,
      profileImage: s.profileImage,
    };
  }

  public static async signTypedData(params: {
    domain: TypedDataDomain;
    types: Record<string, unknown>;
    primaryType: string;
    message: Record<string, unknown>;
  }): Promise<Hex> {
    return Web3AuthService.signTypedData(params);
  }

  public static onStateChange(callback: (state: EmbeddedWalletState) => void): () => void {
    return Web3AuthService.onStateChange((state: Web3AuthUserState) => {
      callback({
        address: state.address,
        walletType: state.walletType,
        isConnected: state.isConnected,
        username: state.username,
        email: state.email,
        profileImage: state.profileImage,
      });
    });
  }

  public static async disconnect(): Promise<void> {
    return Web3AuthService.disconnect();
  }
}
