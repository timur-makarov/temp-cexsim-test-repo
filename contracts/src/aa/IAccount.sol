// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "./PackedUserOperation.sol";

interface IAccount {
    /**
     * @notice Validate user's signature and nonce
     * @dev Must return SIG_VALIDATION_SUCCESS (0) or SIG_VALIDATION_FAILED (1)
     * @param userOp the operation that is about to be executed.
     * @param userOpHash hash of the user's operation data.
     * @param missingAccountFunds missing funds on the EntryPoint which must be deposited.
     */
    function validateUserOp(
        PackedUserOperation calldata userOp,
        bytes32 userOpHash,
        uint256 missingAccountFunds
    ) external returns (uint256 validationData);
}
